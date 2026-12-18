"""
Gradio Web UI - 三欄式劇本轉換介面

參考工業控制介面設計：
- 深色頂部標題列
- 各區塊有色彩標頭 + 邊框
- 底部狀態列
"""

from __future__ import annotations

from core.fanuc_source import revision_suggestions as fanuc_revision_suggestions
from core.robo_programmer_diagnostics import diagnostic_report as robo_programmer_report
import gradio as gr
import tempfile
import os
import re
from pathlib import Path

from core.registry import BrandRegistry
from core.converter import Converter
from core.fanuc_source import NUM, parse_positions
from llm.assistant import ChatAssistant
from llm.engineering import chat_engineering
from ui.verbatim_code import VerbatimCode
from ui.blocks import ScriptTFBlocks
from core.preview import format_source_lines
from ui.target_document import DocumentMode, TargetDocument, parse_edit, plan_edit, explain_line


# ── 全域狀態 ──
registry = BrandRegistry()
registry.load_all()
assistant = ChatAssistant(registry)

_last_action: dict | None = None
_preview_active = False
_export_snapshot: tuple[str, str] | None = None
_original_download: tuple[bytes, str] | None = None
_document: TargetDocument | None = None
_template_approval: tuple[str, str, int, str] | None = None


def _publish(code, report, status, brand, mode, original=None, *, preview=None, issues=()):
    global _document, _template_approval
    _template_approval = None
    _document = TargetDocument(code, brand.upper(), mode, report,
                               original_bytes=original[0] if original else None,
                               original_name=original[1] if original else None,
                               original_text=code if mode == DocumentMode.ORIGINAL else None,
                               conversion_preview=preview, conversion_issues=tuple(issues),
                               evidence_revision=0 if preview is not None else None)
    return code, report, status


def _mark_edited(code, note='中欄文字已編修；正式匯出授權失效。'):
    global _document, _preview_active, _export_snapshot, _original_download, _last_action, _template_approval
    if _document is None:
        return
    _document = _document.edited(code, note)
    _template_approval = None
    _preview_active = True
    _export_snapshot = None
    _original_download = None
    _last_action = None
    assistant.current_result = None


def _sync_target(code, brand):
    if _document is None or _document.brand != brand.upper():
        return False
    if _display_text(_document.code) != _display_text(code):
        _mark_edited(code)
    return True


def _display_text(code):
    return code.replace('\r\n', '\n').replace('\r', '\n')


def _can_export_template(document, checked_revision=None):
    return bool(document and document.mode != DocumentMode.ORIGINAL and document.code.strip()
                and checked_revision == (document.document_id, document.revision)
                and _template_approval == (document.brand, document.document_id, document.revision, document.code)
                and not _preliminary_findings(document, document.code, document.brand))


def download_controls(checked_revision=None):
    document = _document
    return (gr.update(value='下載原檔' if document and document.original_bytes is not None else '下載原文',
                      interactive=bool(document and document.can_download_original)),
            gr.update(value='下載草稿 (.txt)', interactive=bool(document and document.can_download_draft)),
            gr.update(value='匯出初步程式', interactive=_can_export_template(document, checked_revision)))


def get_brand_choices(*, output_only: bool = False) -> list[str]:
    return [name for name in registry.list_brands()
            if not output_only or registry.get(name).emitter is not None]


def load_file(file) -> str:
    if file is None:
        return ""
    path = Path(file) if isinstance(file, str) else Path(file.name)
    try:
        raw = path.read_bytes()
        return raw.decode("utf-16" if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else "utf-8-sig")
    except Exception:
        try:
            return path.read_bytes().decode("cp950")
        except Exception as e:
            return f"[讀取錯誤] {e}"


def auto_detect_brand(file, source_script: str) -> str:
    if file is not None:
        path = Path(file) if isinstance(file, str) else Path(file.name)
        detected = registry.detect_brand_by_extension(str(path))
        if detected:
            return detected
    if source_script.strip():
        detected = registry.detect_brand(source_script)
        if detected:
            return detected
    choices = get_brand_choices()
    return choices[0] if choices else ""


V_UNKNOWN = "未知（預設）"


def v_visibility(brand):
    return gr.update(visible=brand == "YASKAWA")


def _v_selector(side, brand):
    # Only this side's brand can change visibility. Text resets never write it.
    with gr.Group(visible=brand.value == "YASKAWA") as group:
        choice = gr.Radio(
            [V_UNKNOWN, "mm/s", "cm/min"], value=V_UNKNOWN,
            label=f"{side} JBI 線速度 V 單位",
            info="由你指定本檔的 V 單位，工具未讀取控制器設定。",
            interactive=True,
        )
    brand.change(v_visibility, inputs=brand, outputs=group, queue=False)
    return choice


def _kuka_files(source, original, dat_path, dat_text):
    """Locate headings for display only. Module matching belongs to the parser."""
    def location(kind, text, keyword):
        line = next((i for i, s in enumerate(text.splitlines(), 1)
                     if re.match(rf"\s*{keyword}\b", s.lstrip("\ufeff"), re.I)), None)
        return f"{kind} L{line}" if line else kind

    name = original["name"] if original else "貼上文字"
    if original and _display_text(source) != _display_text(original["text"]):
        name += "（已修改）"
    main = f"{location('SRC', source, 'DEF')} · {name}"
    side = f"{location('DAT', dat_text, 'DEFDAT')} · {dat_path.name}" if dat_path else "DAT · 未提供"
    return f"{main}\n{side}\n\n"


def do_convert(source_script: str, source_brand: str, target_brand: str, original_file=None,
               source_v_unit=None, target_v_unit=None, dat_file=None):
    global _last_action, _preview_active, _export_snapshot, _original_download, _document, _template_approval
    # A blocked preview must not retain an earlier convertible/AI-editable job.
    assistant.current_result = None
    _last_action = None
    _preview_active = False
    _export_snapshot = None
    _original_download = None
    _document = None
    _template_approval = None
    if not source_brand or not target_brand:
        return "", "請選擇來源和目標品牌。", "⚠ 品牌未選擇"
    header = ""
    dat_text = None
    if source_brand.upper() == "KUKA" and dat_file:
        path = Path(dat_file) if isinstance(dat_file, (str, Path)) else Path(dat_file.name)
        dat_text = load_file(str(path))
        header = _kuka_files(source_script, original_file, path, dat_text)
        if path.suffix.lower() != ".dat" or dat_text.startswith("[讀取錯誤]"):
            return "", header + "請上傳可讀取的 .dat 檔案。", "❌ DAT 讀取失敗"
    if source_brand.upper() == target_brand.upper():
        _export_snapshot = (source_script, target_brand.upper())
        # Textareas can normalize CRLF to LF. Compare their display values,
        # but return the uploaded bytes, never a re-encoded display string.
        normalize = lambda text: text.replace('\r\n', '\n').replace('\r', '\n')
        if original_file and normalize(source_script) == normalize(original_file["text"]):
            _original_download = (original_file["bytes"], original_file["name"])
        return _publish(source_script, header + "無修改", "無修改", target_brand, DocumentMode.ORIGINAL, _original_download)
    if not source_script.strip():
        return "", "請先輸入或上傳來源劇本。", "⏳ 等待輸入..."
    options = {}
    if dat_text is not None:
        options["dat_text"] = dat_text
    elif source_brand.upper() == "KUKA" and original_file:
        header = _kuka_files(source_script, original_file, None, "")
    if source_brand.upper() == "YASKAWA" and source_v_unit != V_UNKNOWN:
        options["source_v_unit"] = source_v_unit
    if target_brand.upper() == "YASKAWA" and target_v_unit != V_UNKNOWN:
        options["target_v_unit"] = target_v_unit
    draft = None
    try:
        draft = assistant.converter.code_preview(source_script, source_brand, target_brand, **options)
        incomplete = bool(draft.missing) or any(item.status != "已轉換" for item in draft.instructions)
        if incomplete and dat_text is None:
            _preview_active = True
            return _publish(draft.code, header + draft.report(), draft.label, target_brand, DocumentMode.DRAFT, preview=draft)
        if dat_text is not None:
            result = assistant.converter.convert(source_script, source_brand, target_brand, dat_text=dat_text)
        else:
            result = assistant.load_script(source_script, source_brand, target_brand, "MAIN")
        issues = tuple(f'L{r.source_line} {r.status}: {r.explanation}' for r in result.records if r.status != 'ok') + tuple(result.preview_reasons)
        if incomplete or not result.success or result.is_preview:
            assistant.current_result = None
            _preview_active = True
            return _publish(draft.code, header + draft.report(), draft.label, target_brand, DocumentMode.DRAFT, preview=draft, issues=issues)
        if dat_text is not None:
            assistant.current_result = result
            assistant.history = []
        report = header + result.report()
        warnings = len(result.warnings)
        total = len(result.records)
        ok = sum(1 for r in result.records if r.status == "ok")
        status = f"✅ 轉換完成: {ok}/{total} 成功"
        if warnings:
            status += f" | ⚠ {warnings} 個警告"
        _export_snapshot = (result.target_script, target_brand.upper())
        return _publish(result.target_script, report, status, target_brand, DocumentMode.VERIFIED, preview=draft, issues=issues)
    except ValueError as e:
        if draft is None:
            return "", header + f"轉換錯誤：{e}\n程式碼預覽不可用：{e}", "❌ 錯誤：程式碼預覽未支援或來源語法無法解析。"
        _preview_active = True
        return _publish(draft.code, header + draft.report(), draft.label, target_brand, DocumentMode.DRAFT,
                        preview=draft, issues=(str(e),) if dat_text is not None else ())
    except Exception as e:
        return "", f"轉換錯誤：{e}", f"❌ 錯誤: {e}"


def on_file_upload(file):
    script = load_file(file)
    brand = auto_detect_brand(file, script)
    return script, brand


def on_file_upload_for_ui(file):
    script, brand = on_file_upload(file)
    original = None
    if file is not None:
        path = Path(file) if isinstance(file, str) else Path(file.name)
        original = {"bytes": path.read_bytes(), "text": script, "name": path.name}
    return script, brand, original


def upload_for_workspace(file):
    # A different file can have identical text and brand. Invalidate explicitly;
    # relying on source text/brand change events misses that case.
    loaded = on_file_upload_for_ui(file)
    return (*loaded, *reset_workspace())


def convert_for_ui(source_script: str, source_brand: str, target_brand: str, original_file=None,
                   source_v_unit=None, target_v_unit=None, dat_file=None):
    output, report, status = do_convert(source_script, source_brand, target_brand, original_file,
                                        source_v_unit, target_v_unit, dat_file)
    return (gr.update(value=output, label=status if _preview_active else "轉換結果"), report, status,
            gr.update(value=None, visible=False),
            *download_controls())


def clear_conversion():
    global _last_action, _preview_active, _export_snapshot, _original_download, _document, _template_approval
    assistant.current_result = None
    _last_action = None
    _preview_active = False
    _export_snapshot = None
    _original_download = None
    _document = None
    _template_approval = None
    return (gr.update(value="", label="轉換結果"), "", "來源或目標已變更，請重新轉換。",
            gr.update(value=None, visible=False), *download_controls(),
            gr.update(visible=False), "")


def reset_workspace():
    return (*clear_conversion(), None, V_UNKNOWN, V_UNKNOWN)


def invalidate_dat():
    return (*clear_conversion(), None, _download_update(None))


def bind_dat(file, source, brand, target):
    # Session-local snapshot. A delayed reset must never pair an old DAT
    # with new editor text, even if the DEF name happens to be unchanged.
    binding = (str(file), _display_text(source or ""), target) if file and brand == "KUKA" else None
    return (*invalidate_dat(), binding)


def convert_workspace(source, brand, target, original, source_unit, target_unit, file, binding):
    if brand == "KUKA" and file and binding != (str(file), _display_text(source or ""), target):
        clear_conversion()
        message = "來源或品牌已變更，請重新上傳 DAT 或清除附屬檔。"
        return (gr.update(value="", label="轉換結果"), message, message,
                _download_update(None), *download_controls())
    return convert_for_ui(source, brand, target, original, source_unit, target_unit, file)


def invalidate_v_unit():
    previous = _document is not None
    target, _, _, *controls = clear_conversion()
    message = ("V 單位已變更，舊草稿已失效。請重新轉換。" if previous
               else "V 單位已變更，請按「轉換」套用。")
    return target, message, message, *controls, None, _download_update(None)


def chat_respond(message: str, chat_history: list, target_code=None, target_brand=None,
                 source_code="", source_brand="", include_source=False, version="V1"):
    """Chat and proposals share the current target, independent of export mode."""
    global _last_action
    _last_action = None
    history = list(chat_history or [])
    if not message.strip():
        return history, "", gr.update(visible=False), "", gr.update(), gr.update()

    brand = (target_brand or (_document.brand if _document else '')).upper()
    document = _document if _document and _document.brand == brand else None
    if document and target_code is not None:
        _sync_target(target_code, brand)
        document = _document
    if document and not document.code.strip():
        document = None

    def respond(reply, pending=None):
        messages = history + [{"role": "user", "content": message},
                              {"role": "assistant", "content": reply}]
        preview = pending['description'] + "\n\n" + pending['diff'] if pending else ''
        status = '待確認中欄草稿編修｜不可部署' if pending else gr.update()
        return messages, "", gr.update(visible=bool(pending)), preview, gr.update(), status

    try:
        if version == 'V2':
            source = (source_brand, source_code) if include_source and source_code else None
            reply, operation = chat_engineering(assistant, message, history, brand, document, source)
            if operation is None:
                return respond(reply)
        else:
            operation = parse_edit(message, len(document.code.splitlines()) if document else 0)
            if operation is None:
                explanation = explain_line(message, document) if document else None
                if explanation:
                    return respond(explanation)
                source_context = (
                    (source_brand or '', source_code)
                    if include_source and source_code and source_code.strip() else None
                )
                reply, operation = assistant.chat_target(
                    message, history, brand, document.code if document else '', source_context
                )
                if operation is None:
                    return respond(reply)
                if operation.get('action') == 'insert_digital_io':
                    return respond('I/O 編修請直接指定中欄行號、目標訊號與狀態，不由模型填入。')
        if document is None:
            return respond('中欄還沒有此目標品牌的程式碼；請先轉換，再提出編修。')
        if document is not _document:
            return respond('中欄或目標已變更，請重新提出編修。')
        pending = plan_edit(operation, document)
    except (ValueError, ArithmeticError) as error:
        return respond(str(error))

    if not pending['diff']:
        return respond('這項操作不會改變中欄程式碼。')
    pending['document'] = document
    _last_action = pending
    return respond(pending['description'].rstrip('。') + '。請先檢查差異再確認套用。', pending)


def apply_pending_action(target_code=None, target_brand=None):
    global _last_action
    pending = _last_action
    if target_code is not None and target_brand:
        _sync_target(target_code, target_brand)
    _last_action = None
    if pending is None:
        return gr.update(), '無待確認的編修。', gr.update(visible=False)
    if (pending.get('document') is not _document
            or (target_brand and target_brand.upper() != pending.get('brand'))):
        return gr.update(), '中欄或目標已變更，請重新提出編修並確認。', gr.update(visible=False)
    _mark_edited(pending['updated'], '已套用：' + pending['description'])
    return gr.update(value=_document.code, label=_document.label), _document.label, gr.update(visible=False)


def cancel_action():
    global _last_action
    _last_action = None
    return gr.update(visible=False)


def export_script(target_script: str, target_brand: str):
    """Native extension requires the unchanged, approved formal result."""
    if not _sync_target(target_script, target_brand):
        return None
    if not _document.can_export_formal or _export_snapshot != (_document.code, target_brand.upper()):
        return None
    # 根據品牌決定副檔名
    ext_map = {
        "fanuc": ".ls",
        "abb": ".mod",
        "kuka": ".src",
        "ruby": ".script",
        "yaskawa": ".jbi",
    }
    ext = ext_map.get(target_brand.lower(), ".txt")
    filename = f"converted_{target_brand.lower()}{ext}"
    return _write_download(filename, _document.code.encode('utf-8'))


def _write_download(filename, content):
    tmp_dir = tempfile.mkdtemp()
    filepath = os.path.join(tmp_dir, filename)
    Path(filepath).write_bytes(content)
    return filepath


def download_original(target_script: str, target_brand: str):
    if not _sync_target(target_script, target_brand) or not _document.can_download_original:
        return None
    if _document.original_bytes is not None:
        return _write_download(_document.original_name, _document.original_bytes)
    return _write_download(f'original_{target_brand.lower()}.txt', _document.original_text.encode('utf-8'))


def download_draft(target_script: str, target_brand: str):
    if not _sync_target(target_script, target_brand) or not _document.can_download_draft:
        return None
    return _write_download(f'{target_brand.lower()}_DRAFT.txt', target_script.encode('utf-8'))


def _download_update(path):
    return gr.update(value=path, visible=path is not None,
                     label=f'儲存 {Path(path).name}' if path else '下載檔案')


def export_template(target_script: str, target_brand: str, checked_revision=None):
    """Save visible target code as a review-only template, never a native file."""
    brand = (target_brand or '').upper()
    if not target_script or not target_script.strip() or not _sync_target(target_script, brand):
        return None
    document = _document
    if (not _can_export_template(document, checked_revision)
            or document.brand != brand or _display_text(document.code) != _display_text(target_script)):
        return None
    header = f'Script TF | {brand} 初步程式樣板 | 未驗證，不可直接上機\n\n'
    return _write_download(f'{brand.lower()}_TEMPLATE.txt', (header + target_script).encode('utf-8'))


def export_template_for_ui(target_script: str, target_brand: str, checked_revision=None):
    return _download_update(export_template(target_script, target_brand, checked_revision))


def original_for_ui(target_script, target_brand):
    return _download_update(download_original(target_script, target_brand))


def draft_for_ui(target_script, target_brand):
    return _download_update(download_draft(target_script, target_brand))


def target_edited(code, brand):
    _sync_target(code, brand)
    return (_document.report() if _document else '',
            _document.label if _document else '請先轉換。', *download_controls(),
            gr.update(value=None, visible=False), gr.update(visible=False))


def target_input_for_ui(code, brand):
    if brand == "YASKAWA" and not (code or "").strip():
        clear_conversion()
        return (gr.update(label="轉換結果"), "", "目標已清空，請重新轉換。",
                *download_controls(), _download_update(None), gr.update(visible=False),
                "", None, V_UNKNOWN)
    result = target_edited(code, brand)
    label = _document.label if _document and _document.mode == DocumentMode.DRAFT else '轉換結果'
    return gr.update(label=label), *result, "", None, gr.skip()


def swap_chat(history, inactive):
    return inactive or [], history, cancel_action(), "", ""


def versioned_chat(message, history, code, brand, version, source_code, source_brand, include_source, checked_revision):
    return chat_for_ui(message, history, code, brand, source_code, source_brand, include_source, checked_revision, version)


def chat_for_ui(message, history, code, brand, source_code, source_brand, include_source, checked_revision=None, version="V1"):
    result = chat_respond(message, history, code, brand, source_code, source_brand, include_source, version)
    return (*result, _document.report() if _document else '', *download_controls(checked_revision), gr.update(value=None, visible=False))


def apply_for_ui(code, brand, checked_revision=None):
    result = apply_pending_action(code, brand)
    return (*result, _document.report() if _document else '', *download_controls(checked_revision), gr.update(value=None, visible=False))


def check_target_with_diagnostics(code, brand):
    """Add read-only vendor diagnostics to the explicit Check button."""
    external = None
    if (brand or '').upper() == 'FANUC' and (code or '').strip():
        external = robo_programmer_report(code)
    report, *controls = check_target_for_ui(code, brand)
    if external:
        suggestions = fanuc_revision_suggestions(code)
        if suggestions:
            report = '\n'.join(['【FANUC 修訂建議｜目前中欄行號】', *suggestions]) + '\n\n' + report
        report += '\n\n' + external
    return (report, *controls)


def check_target_for_ui(code, brand):
    """Review the visible target and issue a session-local pass for this revision only."""
    global _template_approval
    _template_approval = None
    text = _display_text(code or '')
    brand = (brand or '').upper()
    _sync_target(code or '', brand)
    document = _document
    previous = document.report() if document and document.brand == brand else ''
    if not text.strip():
        return ('請先轉換或在中欄輸入目標程式。', '⚠ 中欄沒有可檢查的內容',
                gr.update(selected='report'), None, gr.update(interactive=False), _download_update(None))

    findings = _preliminary_findings(document, text, brand)
    heading = f'【{brand} 中欄初步檢查】'
    results = findings or ['未發現本次規則涵蓋的問題。']
    checked_revision = None
    if (not findings and document and document.brand == brand
            and document.mode != DocumentMode.ORIGINAL and _display_text(document.code) == text):
        checked_revision = (document.document_id, document.revision)
        _template_approval = (document.brand, document.document_id, document.revision, document.code)
    is_original = bool(document and document.brand == brand and document.mode == DocumentMode.ORIGINAL)
    if is_original:
        button_label = '下載原檔' if document.original_bytes is not None else '下載原文'
        note = f'同品牌原文沒有轉換，不產生初步程式樣板。要取得原文，請按「{button_label}」。'
    else:
        note = ('初步檢查通過，可匯出 .txt 樣板。' if checked_revision else '未開放匯出初步程式。')
    report = '\n'.join([heading, *results, note, '初步檢查包含轉換狀態與目前文字，不等於品牌編譯或上機驗證。'])
    if previous:
        report += '\n\n【原轉換／編修報告】\n' + previous
    if findings:
        status = f'⚠ 初步檢查：{len(findings)} 項待確認'
    elif is_original:
        status = '同品牌原文檢查完成（僅供檢視）'
    else:
        status = '初步檢查完成（非品牌編譯驗證）'
    return (report, status, gr.update(selected='report'), checked_revision,
            gr.update(interactive=checked_revision is not None), _download_update(None))


def _preliminary_findings(document, code, brand):
    """Use immutable conversion evidence, never search report/TODO prose.

    Edits keep original semantic gaps and invalidate the evidence's revision.
    Only a new conversion currently provides evidence for the edited text.
    The export entry point runs this same check, not just the UI button.
    """
    findings = []
    if document is None or document.brand != brand:
        findings.append('沒有相同目標品牌與文件的轉換驗證依據；尚未核對。')
    elif document.mode != DocumentMode.ORIGINAL:
        preview = document.conversion_preview
        if preview is None:
            findings.append('沒有本文件的結構化轉換驗證依據；尚未核對。')
        else:
            for item in preview.instructions:
                if item.status != '已轉換' or item.missing:
                    findings.append(f'來源 L{item.operation.source_line} {item.target_instruction}：{item.status}；' + '；'.join(item.missing))
            for item in preview.missing:
                findings.append(f'未解缺件 {item.field}：{item.description}；影響 {format_source_lines(item.source_lines)}')
        findings.extend(document.conversion_issues)
        if document.evidence_revision != document.revision:
            if document.original_text is not None:
                findings.append('已檢查目前中欄文字；編修後尚未核對完整程式，仍可下載 .txt 草稿。')
            else:
                findings.append('編修後尚未核對；原轉換的驗證依據不適用目前修訂，仍可下載 .txt 草稿。')

    lines = _display_text(code).splitlines()
    prefix = {'ABB':'!', 'FANUC':'!', 'KUKA':';', 'RUBY':'//', 'YASKAWA':"'"}.get(brand)
    active = [(i, line.split(prefix, 1)[0] if prefix else line) for i, line in enumerate(lines, 1)]
    placeholders = [i for i, line in active if re.search(r'<[^<>\n]+>', line)]
    if placeholders:
        positions = ', '.join(map(str, placeholders[:20]))
        suffix = f' 等 {len(placeholders)} 行' if len(placeholders) > 20 else ''
        findings.append(f'疑似有待補的佔位欄位：中欄第 {positions} 行{suffix}。')
    if brand == 'FANUC':
        starts = [i for i, line in active if re.match(r'^\s*/PROG\b', line, re.I)]
        ends = [i for i, line in active if re.match(r'^\s*/END\b', line, re.I)]
        if len(starts) > 1 or len(ends) > 1:
            findings.append(f'中欄有多個 FANUC 程式區塊：/PROG 在 {starts}，/END 在 {ends}。請核對是否重複貼入。')
        elif (starts or ends) and (not starts or not ends or starts[0] >= ends[0]):
            findings.append('FANUC 的 /PROG 和 /END 未成對或順序不正確。')
        elif starts and ends:
            motion_sections = [i for i, line in active if re.fullmatch(r'\s*/MN\s*', line, re.I)]
            positions = [i for i, line in active if re.match(r'^\s*/POS\b', line, re.I)]
            if not motion_sections:
                findings.append('FANUC 中欄缺少 /MN 指令區段；請在第一筆指令前補回 /MN。')
            elif len(motion_sections) > 1:
                findings.append(f'FANUC 中欄有重複的 /MN：第 {", ".join(map(str, motion_sections))} 行。')
            elif not starts[0] < motion_sections[0] < min([ends[0], *positions]):
                findings.append('FANUC 的 /MN 須在 /PROG 之後，並位於 /POS（若有）與 /END 之前。')
            else:
                findings[:0] = _inspect_fanuc_body(active, motion_sections[0], positions, ends[0])

    return findings


def _inspect_fanuc_body(active, motion_start, positions, end):
    """Check supported local point data and timed waits in the current LS text."""
    findings = []
    refs = {}
    position_start = min([end, *positions])
    for number, line in active:
        if not motion_start < number < position_start:
            continue
        statement = re.sub(r'^\s*\d+\s*:\s*', '', line).strip().rstrip(';').strip()
        # A point name mentioned in a string is not a position reference.
        tokens = re.sub(r'"(?:[^"]|"")*"', '', statement)
        for match in re.finditer(r'\bP\s*\[\s*(\d+)\s*(?=[:\]])', tokens, re.I):
            refs.setdefault(int(match[1]), []).append(number)
        if re.match(r'^WAIT\b', statement, re.I) and (
                re.search(r'\(\s*sec\b', statement, re.I)
                or re.match(r'^WAIT\s+[-+.\d]', statement, re.I)):
            wait = re.fullmatch(rf'WAIT\s+({NUM})\s*\(\s*sec\s*\)', statement, re.I)
            if not wait or float(wait[1]) < 0:
                findings.append(f'中欄第 {number} 行：時間等待格式或秒數無法核對，例：WAIT 1(sec) ;。')

    if not refs:
        return findings
    if not positions:
        point_list = '、'.join(f'P[{point}]（中欄 {format_source_lines(lines)}）' for point, lines in sorted(refs.items()))
        findings.append(f'中欄缺少 /POS 點位區段，無法核對引用的教點：{point_list}。')
        return findings
    if len(positions) != 1:
        findings.append(f'中欄有重複的 /POS：{format_source_lines(positions)}；無法核對教點。')
        return findings

    pos_rows = [line for number, line in active if position_start < number < end]
    points = parse_positions('/POS\n' + '\n'.join(pos_rows) + '\n/END')
    # Normalize numeric references without accepting two spellings of one definition.
    normalized = {}
    group_mask = next((line for number, line in active
                       if number < motion_start and re.match(r'\s*DEFAULT_GROUP\s*=', line, re.I)), None)
    if group_mask and not re.fullmatch(r'\s*DEFAULT_GROUP\s*=\s*1(?:\s*,\s*\*)*\s*;?\s*', group_mask, re.I):
        findings.append('中欄 DEFAULT_GROUP 不在目前可核對的單一 GP1 範圍；未確認教點資料。')
        return findings
    for key, value in points.items():
        point = int(key)
        normalized[point] = None if point in normalized else value
    for point, lines in sorted(refs.items()):
        location = f'中欄 {format_source_lines(lines)}'
        if point not in normalized:
            findings.append(f'P[{point}] 未在中欄 /POS 定義（{location}）。')
        elif normalized[point] is None:
            findings.append(f'P[{point}] 的 /POS 定義無法核對（{location}）；請核對重複點位、群組、欄位與單位。')
    return findings


# ── CSS 樣式 ──

CSS_TEXT = """
/* 全域背景 */
.gradio-container {
    background: #e8ecf1 !important;
    max-width: 100% !important;
    padding-top: 0 !important;
}

/* 頂部標題列 */
.app-header {
    background: linear-gradient(135deg, #1a2332 0%, #2c3e50 100%);
    color: white;
    padding: 16px 28px;
    border-radius: 0 0 10px 10px;
    margin: -8px -8px 14px -8px;
    box-shadow: 0 3px 10px rgba(0,0,0,0.3);
    display: flex;
    align-items: center;
    justify-content: space-between;
}
.app-header-left h1 {
    color: #fff !important; margin: 0 !important; font-size: 21px !important; font-weight: 700;
}
.app-header-left p {
    color: #94a3b8 !important; margin: 4px 0 0 0 !important; font-size: 13px !important;
}
.app-header-right {
    display: flex; gap: 10px; align-items: center; flex-wrap: wrap;
}
.app-header .robo-programmer-link {
    display: inline-block; padding: 6px 12px; border: 1px solid #67e8f9;
    border-radius: 8px; color: #e0f2fe; font-size: 13px; font-weight: 600;
    text-decoration: none;
}
.app-header .robo-programmer-link:hover,
.app-header .robo-programmer-link:focus-visible {
    background: #164e63; color: #fff; text-decoration: underline;
}
.header-badge {
    display: inline-block; padding: 4px 12px; border-radius: 20px;
    font-size: 12px; font-weight: 600;
}
.badge-green { background: #166534; color: #4ade80; }
.badge-yellow { background: #713f12; color: #fbbf24; }

/* 區塊欄位 - 使用 elem_classes 套用到 gr.Column */
.col-source {
    background: #fff !important;
    border: 2px solid #0ea5e9 !important;
    border-radius: 8px !important;
    overflow: hidden;
    box-shadow: 0 2px 8px rgba(0,0,0,0.08);
}
.col-target {
    background: #fff !important;
    border: 2px solid #22c55e !important;
    border-radius: 8px !important;
    overflow: hidden;
    box-shadow: 0 2px 8px rgba(0,0,0,0.08);
}
.col-chat {
    background: #fff !important;
    border: 2px solid #f59e0b !important;
    border-radius: 8px !important;
    overflow: hidden;
    box-shadow: 0 2px 8px rgba(0,0,0,0.08);
}

/* 區塊標題橫條 (HTML 元素) */
.section-bar {
    padding: 10px 18px;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1.5px;
    color: #fff;
    margin: 0;
}
.section-bar-source { background: linear-gradient(90deg, #0369a1, #0ea5e9); }
.section-bar-target { background: linear-gradient(90deg, #15803d, #22c55e); }
.section-bar-chat   { background: linear-gradient(90deg, #b45309, #f59e0b); }

/* 程式碼區域 */
.code-area textarea {
    font-family: 'Consolas', 'Monaco', 'Courier New', monospace !important;
    font-size: 13px !important; line-height: 1.6 !important;
    background: #f1f5f9 !important; color: #1e293b !important; border: 1px solid #cbd5e1 !important;
    border-radius: 4px !important;
}
.code-area-target textarea {
    font-family: 'Consolas', 'Monaco', 'Courier New', monospace !important;
    font-size: 13px !important; line-height: 1.6 !important;
    background: #f0fdf4 !important; color: #1e293b !important; border: 1px solid #86efac !important;
    border-radius: 4px !important;
}
/* gr.Code 用 CodeMirror 渲染，不是 textarea，文字顏色要單獨覆寫 */
.code-area .cm-editor, .code-area .cm-scroller, .code-area .cm-gutters {
    background: #f1f5f9 !important;
}
.code-area .cm-content, .code-area .cm-line, .code-area .cm-gutterElement {
    color: #1e293b !important;
}
.code-area-target .cm-editor, .code-area-target .cm-scroller, .code-area-target .cm-gutters {
    background: #f0fdf4 !important;
}
.code-area-target .cm-content, .code-area-target .cm-line, .code-area-target .cm-gutterElement {
    color: #1e293b !important;
}
.report-area { min-height: 0; min-width: 0; }
.report-area textarea {
    /* Keep a separate scroll viewport even when Gradio measures this hidden tab. */
    box-sizing: border-box;
    flex: 1 1 0;
    min-block-size: 0 !important;
    max-block-size: none !important;
    overflow-y: auto !important;
    overscroll-behavior-y: contain;
    scrollbar-gutter: stable;
    font-family: 'Consolas', monospace !important;
    font-size: 12px !important; line-height: 1.5 !important;
    background: #fffbeb !important; color: #1e293b !important; border: 1px solid #fde68a !important;
}

/* 目標品牌和兩個動作共用同一列高度。 */
.target-controls {
    display: grid !important;
    grid-template-columns: minmax(0, 3fr) minmax(78px, 2fr);
    align-items: stretch !important;
    gap: 8px !important;
}
.target-controls > *, .target-actions { min-width: 0 !important; }
.target-actions {
    display: grid !important;
    grid-template-rows: repeat(2, minmax(0, 1fr));
    gap: 3px !important;
}
.target-actions button {
    box-sizing: border-box;
    width: 80%;
    justify-self: center;
    height: 100%;
    min-height: 0 !important;
    padding: 0 4px !important;
    border-radius: 6px !important;
    font-weight: 700 !important;
}
.target-actions .convert-btn {
    background: linear-gradient(90deg, #0ea5e9, #22c55e) !important;
    color: #fff !important;
}
.target-actions .check-btn {
    background: #ecfdf5 !important;
    color: #14532d !important;
    border-color: #86efac !important;
}
.target-actions > * { min-height: 0 !important; }
.target-actions button:hover { filter: brightness(.95); }

/* Equal outer edges without stretching or centering the contents. */
.workspace-row {
    display: grid !important;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    align-items: stretch !important;
}
.workspace-row > :is(.col-source, .col-target, .col-chat) {
    min-width: 0 !important;
    justify-content: flex-start !important;
}
/* The parent already spaces its rows; use one gap, not gap + margin. */
.gradio-container :has(> .workspace-row + .status-bar) { row-gap: 10px !important; }
.source-controls {
    display: grid !important;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    align-items: start !important;
}
.source-controls > * { min-width: 0 !important; }
:is(.code-area, .code-area-target) .cm-editor {
    height: clamp(200px, 48vh, 440px) !important;
    max-height: 440px !important;
    min-height: 0 !important;
    overflow: hidden;
}
:is(.code-area, .code-area-target) .cm-scroller {
    flex: 1 1 0 !important;
    min-height: 0 !important;
    overflow: auto !important;
    overscroll-behavior: contain;
}
.confirm-area textarea {
    max-height: 160px !important;
    overflow-y: auto !important;
    overscroll-behavior-y: contain;
}

/* 套用 / 取消 / 送出按鈕 */
.apply-btn button {
    background: linear-gradient(90deg, #22c55e, #16a34a) !important;
    color: #fff !important; border: none !important; font-weight: 700 !important;
    border-radius: 6px !important;
}
.cancel-btn button {
    background: #64748b !important; color: #fff !important;
    border: none !important; font-weight: 600 !important; border-radius: 6px !important;
}
.send-btn button {
    background: linear-gradient(90deg, #f59e0b, #d97706) !important;
    color: #fff !important; border: none !important; font-weight: 700 !important;
    border-radius: 6px !important;
}

/* 匯出按鈕 */
.export-btn button {
    background: linear-gradient(90deg, #6366f1, #8b5cf6) !important;
    color: #fff !important; border: none !important; font-weight: 700 !important;
    border-radius: 6px !important;
}

/* 操作確認區 */
.confirm-area {
    background: #fef3c7 !important; border: 2px solid #f59e0b !important;
    border-radius: 6px !important; padding: 10px !important; margin: 6px 0 !important;
}

/* 底部狀態列 */
.status-bar {
    background: #1e293b !important;
    padding: 6px 20px !important;
    border-radius: 8px !important;
    margin-top: 0 !important;
}
.status-bar input, .status-bar textarea {
    background: transparent !important; border: none !important;
    color: #94a3b8 !important; font-size: 13px !important; font-weight: 600 !important;
}

/* Chatbot */
.chatbot-box {
    border: 1px solid #e2e8f0 !important; border-radius: 6px !important;
    background: #f8fafc !important;
}

/* The editors set the desktop row height; switching tabs must not move it. */
.workspace-row > .col-chat {
    contain: size;
    min-height: 610px;
}
.col-chat > :first-child { flex: 0 0 auto !important; }
.assistant-tabs {
    display: flex !important;
    flex-direction: column;
    justify-content: flex-start !important;
    flex: 1 1 0 !important;
    min-height: 0;
    margin: 0 !important;
}
.assistant-tabs [role="tablist"] {
    justify-content: center !important;
    flex: 0 0 auto;
}
.assistant-tabs [role="tab"] {
    min-width: 0;
    white-space: normal;
}
.assistant-tabs .tabitem {
    flex: 1 1 0 !important;
    min-height: 0;
    min-width: 0;
    justify-content: flex-start !important;
    padding: 8px 10px 12px !important;
}
.assistant-tabs .tabitem > .column,
.assistant-tabs .tabitem > .column > .form:has(> .report-area),
.assistant-tabs :is(.report-area, .block.help-scroll, .chatbot-box) {
    flex: 1 1 0 !important;
    min-height: 0 !important;
    min-width: 0;
}
.assistant-tabs .report-area { display: flex; flex-direction: column; }
.assistant-tabs .report-area label {
    display: flex;
    flex: 1 1 0;
    flex-direction: column;
    min-height: 0;
}
.assistant-tabs .report-area .input-container { flex: 1 1 0; min-height: 0; align-items: stretch; }
.assistant-tabs .report-area textarea { height: auto !important; }
.assistant-tabs .help-scroll {
    box-sizing: border-box;
    overflow-wrap: anywhere;
}
.assistant-tabs .block.help-scroll { overflow: hidden; }
.assistant-tabs .block.help-scroll > :has(> .prose.help-scroll) { height: 100%; }
.assistant-tabs .prose.help-scroll {
    height: 100%;
    overflow: auto;
    overscroll-behavior-y: contain;
    scrollbar-gutter: stable;
}
.assistant-tabs .help-scroll table { width: 100%; table-layout: fixed; }
.assistant-tabs .chatbot-box { margin: 0 !important; }
.assistant-tabs .chatbot-box { height: auto !important; }
.assistant-tabs .chatbot-box :is(.wrapper, [role="log"]) {
    flex: 1 1 0;
    min-height: 0;
}
.assistant-tabs .chatbot-box [role="log"] { overflow-y: auto; }
.assistant-tabs .chat-compose { align-items: flex-start; flex: 0 0 auto !important; }
.assistant-tabs .chat-compose { flex-wrap: wrap; }
.assistant-tabs .chat-compose > .chat-command {
    box-sizing: border-box;
    min-width: min(100%, 150px) !important;
    gap: 7px !important;
    padding: 8px 10px 10px;
    border: 1px solid var(--border-color-primary, #e2e8f0);
    border-radius: 6px;
    background: var(--block-background-fill, #fff);
}
.chat-command .chat-command-input.block {
    padding: 0 !important;
    margin: 0 !important;
    border: 0 !important;
    box-shadow: none !important;
    background: transparent !important;
}
.chat-command > .form:has(> .chat-command-input) {
    padding: 0 !important;
    margin: 0 !important;
    border: 0 !important;
    background: transparent !important;
    box-shadow: none !important;
}
.chat-command .chat-command-header {
    display: grid !important;
    grid-template-columns: minmax(0, 1fr) max-content;
    align-items: center !important;
    gap: 3px !important;
    padding-inline: 0;
}
.chat-command .chat-command-header > * {
    min-width: 0 !important;
    padding: 0 !important;
    background: transparent !important;
    border: 0 !important;
}
/* Gradio adds its default padding to the HTML wrapper, not the title text. */
.chat-command-header .html-container:has(> .chat-command-title) {
    padding-block: 3px !important;
}
.chat-command .chat-command-title { font-size: 13px; }
.chat-command .chat-collapse { justify-self: end; width: max-content !important; }
/* Keep a native keyboard-operable checkbox, but draw its two visual states. */
.chat-command .chat-collapse label {
    position: relative;
    display: grid;
    place-items: center;
    box-sizing: border-box;
    width: 30px;
    height: 28px;
    padding: 0 !important;
    border: 0 !important;
    border-radius: 4px;
    background: transparent;
}
.chat-command .chat-collapse label,
.chat-command .chat-collapse label span { font-size: 0 !important; }
.chat-command .chat-collapse input {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    margin: 0;
    opacity: 0;
    cursor: pointer;
}
.chat-command .chat-collapse label::after {
    content: "";
    width: 9px;
    height: 9px;
    border-right: 2px solid currentColor;
    border-bottom: 2px solid currentColor;
    transform: translateY(2px) rotate(225deg);
    pointer-events: none;
}
.chat-command .chat-collapse label:has(input:checked)::after {
    transform: translateY(-2px) rotate(45deg);
}
.chat-command .chat-collapse label:hover { background: var(--background-fill-secondary, #f1f5f9); }
.chat-command .chat-collapse label:has(input:focus-visible) {
    outline: 2px solid var(--color-accent, #ea580c);
    outline-offset: 1px;
}
/* Keep the textbox's native accessible label without showing a duplicate. */
.chat-command-input [data-testid="block-info"] {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
}
.chat-command textarea { resize: none; }
.chat-command:has(.chat-collapse input:checked) textarea {
    box-sizing: border-box;
    height: 40px !important;
    min-height: 40px !important;
    max-height: 40px !important;
    overflow-y: auto !important;
    overscroll-behavior-y: contain;
}
.col-chat .gap { gap: 6px !important; }

/* 欄位內部 padding */
.col-source > .block, .col-target > .block, .col-chat > .block {
    padding: 0 !important;
}
.col-source .form, .col-target .form, .col-chat .form,
.col-source .block, .col-target .block, .col-chat .block {
    padding-left: 14px !important;
    padding-right: 14px !important;
}
.col-chat .block {
    padding-left: 8px !important;
    padding-right: 8px !important;
}

/* Keep the short drop zone readable instead of clipping Gradio's tall default prompt. */
.source-upload button[aria-label] .wrap {
    box-sizing: border-box;
    min-height: 0;
    margin: 0;
    padding: 22px 4px 6px;
    font-size: 12px;
    line-height: 1.25;
    overflow-wrap: anywhere;
}
.source-upload .wrap .icon-wrap {
    width: 16px;
    line-height: 0;
    margin-bottom: 4px;
}
.source-upload .wrap .or { margin: 2px 0; }

.target-downloads {
    display: grid !important;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    box-sizing: border-box;
    width: 100%;
    padding: 0 12px 12px;
}
.target-downloads > * { min-width: 0 !important; }
.target-downloads > .download-link { grid-column: 1 / -1; }
.source-downloads { box-sizing: border-box; width: 100%; padding: 0 12px 12px; }
.source-downloads > * { min-width: 0 !important; }
/* Gradio puts the dashed border on the file component, not its upload button. */
.source-controls > .source-upload {
    box-sizing: border-box;
    width: min(80%, calc(100% - 16px)) !important;
    justify-self: center;
    padding-inline: 4px !important;
}
.source-upload [data-testid="status-tracker"] {
    box-sizing: border-box;
    inset-inline: 0;
    width: 100%;
}

/* Responsive breakpoint: adjust max-width here to choose when the panels stack. */
@media (max-width: 800px) {
    .workspace-row, .source-controls, .target-controls, .target-downloads,
    .chat-compose, .status-bar {
        display: grid !important;
        grid-template-columns: minmax(0, 1fr);
    }
    .workspace-row > :is(.col-source, .col-target, .col-chat) {
        box-sizing: border-box;
        width: 100%;
        min-width: 0 !important;
    }
    .workspace-row > .col-chat {
        contain: none;
        min-height: 0;
    }
    .assistant-tabs {
        flex: 0 0 auto !important;
        height: clamp(610px, 80vh, 760px);
    }
    .chat-compose > *, .status-bar > * { min-width: 0 !important; }
    .target-actions button {
        width: 100%;
        min-height: 40px !important;
    }
    .app-header { flex-direction: column; align-items: flex-start; gap: 10px; }
    .app-header-right { flex-wrap: wrap; }
}

/* 隱藏 footer */
footer { display: none !important; }
"""

HEAD_CONTENT = f"<style>{CSS_TEXT}</style>"


def _ollama_badge() -> str:
    if assistant.check_ollama():
        return '<span class="header-badge badge-green">Ollama ON</span>'
    return '<span class="header-badge badge-yellow">Ollama OFF</span>'


# ── 建立 UI ──

def build_ui() -> gr.Blocks:

    with ScriptTFBlocks(title="Script TF - 跨品牌機器人劇本轉換") as app:

        # ══════════════════════
        # 頂部標題列
        # ══════════════════════
        gr.HTML(f"""
        <div class="app-header">
            <div class="app-header-left">
                <h1>&#9881; Script TF &mdash; 跨品牌機器人劇本轉換工具</h1>
                <p>上傳或貼入來源劇本 &#8594; 選擇目標品牌 &#8594; 一鍵轉換 &nbsp;|&nbsp; 右側對話窗支援自然語言編修</p>
            </div>
            <div class="app-header-right">
                {_ollama_badge()}
                <span class="header-badge badge-green">{len(get_brand_choices())} 品牌</span>
                <a class="robo-programmer-link" href="http://127.0.0.1:4220/"
                   target="_blank" rel="noopener noreferrer"
                   title="開啟本機離線診斷工具（需先啟動；請手動載入 .LS）">開啟 Robo Programmer</a>
            </div>
        </div>
        """)

        # ══════════════════════
        # 三欄主體
        # ══════════════════════
        with gr.Row(equal_height=True, elem_classes=["workspace-row"]):

            # ── 左欄：來源劇本 ──
            with gr.Column(scale=4, min_width=300, elem_classes=["col-source"]):
                gr.HTML('<div class="section-bar section-bar-source">&#128196; &nbsp; 來源劇本 SOURCE</div>')
                with gr.Row(elem_classes=["source-controls"]):
                    source_brand = gr.Dropdown(
                        choices=get_brand_choices(),
                        value=get_brand_choices()[0] if get_brand_choices() else None,
                        label="來源品牌", scale=2,
                    )
                    file_upload = gr.File(
                        label="上傳檔案",
                        file_types=[".ls", ".tp", ".mod", ".rapid", ".src",
                                    ".krl", ".script", ".rb", ".jbi", ".txt"],
                        height=120,
                        scale=3, elem_classes=["source-upload"],
                    )
                source_v_unit = _v_selector("來源", source_brand)
                with gr.Group(visible=source_brand.value == "KUKA") as dat_group:
                    dat_file = gr.File(
                        label="KUKA 附屬檔 DAT（選填）", file_types=[".dat"],
                        height=108, elem_classes=["source-upload"], interactive=True,
                    )
                source_brand.change(lambda brand: gr.update(visible=brand == "KUKA"),
                                    source_brand, dat_group, queue=False)
                source_script = VerbatimCode(
                    label="劇本內容", lines=24,
                    language=None, show_line_numbers=True,
                    interactive=True,
                    elem_classes=["code-area"],
                )
                with gr.Row(elem_classes=["source-downloads"]):
                    original_btn = gr.Button('下載原文', interactive=False)
                original_link = gr.DownloadButton(label="下載檔案", visible=False)

            # ── 中欄：目標劇本 ──
            with gr.Column(scale=4, min_width=300, elem_classes=["col-target"]):
                gr.HTML('<div class="section-bar section-bar-target">&#128204; &nbsp; 目標劇本 TARGET</div>')
                with gr.Row(elem_classes=["target-controls"]):
                    with gr.Column(min_width=0, elem_classes=["target-brand-cell"]):
                        target_brand = gr.Dropdown(
                            choices=get_brand_choices(output_only=True),
                            value=(
                                get_brand_choices(output_only=True)[1]
                                if len(get_brand_choices(output_only=True)) > 1 else None
                            ),
                            label="目標品牌",
                        )
                    with gr.Column(min_width=0, elem_classes=["target-actions"]):
                        convert_btn = gr.Button("▶ 轉換", variant="primary", elem_classes=["convert-btn"])
                        check_btn = gr.Button("檢查", variant="secondary", elem_classes=["check-btn"])
                target_v_unit = _v_selector("目標", target_brand)
                target_script = VerbatimCode(
                    label="轉換結果", lines=22,
                    buttons=["copy"],
                    language=None, show_line_numbers=True,
                    interactive=True,
                    elem_classes=["code-area-target"],
                )
                with gr.Row(elem_classes=["target-downloads"]):
                    draft_btn = gr.Button('下載草稿 (.txt)', interactive=False)
                    export_btn = gr.Button(
                        "匯出初步程式", variant="secondary",
                        interactive=False,
                        elem_classes=["export-btn"],
                    )
                    export_file = gr.DownloadButton(label="下載檔案", visible=False, elem_classes=["download-link"])

            # ── 右欄：AI 助手 ──
            with gr.Column(scale=4, min_width=300, elem_classes=["col-chat"]):
                gr.HTML('<div class="section-bar section-bar-chat">&#129302; &nbsp; AI 助手 ASSISTANT</div>')
                with gr.Tabs(elem_classes=["assistant-tabs"]) as assistant_tabs:

                    with gr.Tab("對話編修", id="chat"):
                        version = gr.Radio([("V1", "V1"), ("工程對話 V2", "V2")],
                                           value="V1", show_label=False, container=False)
                        inactive = gr.State([])
                        chatbot = gr.Chatbot(
                            label="對話", height=360,
                            elem_classes=["chatbot-box"],
                        )
                        with gr.Group(
                            visible=False, elem_classes=["confirm-area"],
                        ) as confirm_group:
                            action_desc = gr.Textbox(
                                label="待確認的差異", interactive=False, lines=8, max_lines=16,
                            )
                            with gr.Row():
                                apply_btn = gr.Button(
                                    "✔ 套用", variant="primary",
                                    size="sm", elem_classes=["apply-btn"],
                                )
                                cancel_btn = gr.Button(
                                    "✖ 取消", variant="secondary",
                                    size="sm", elem_classes=["cancel-btn"],
                                )
                        with gr.Row(elem_classes=["chat-compose"]):
                            with gr.Column(scale=4, min_width=0, elem_classes=["chat-command"]):
                                with gr.Row(elem_classes=["chat-command-header"]):
                                    gr.HTML('<span aria-hidden="true">輸入指令</span>',
                                            elem_classes=["chat-command-title"])
                                    gr.Checkbox(label="摺疊", value=False, elem_classes=["chat-collapse"])
                                chat_input = gr.Textbox(
                                    label="輸入指令",
                                    placeholder="例：把速度降低30%...",
                                    lines=1, max_lines=6, elem_classes=["chat-command-input"],
                                )
                            with gr.Column(scale=2, min_width=135):
                                send_btn = gr.Button(
                                    "送出", variant="primary", elem_classes=["send-btn"],
                                )
                                include_source = gr.Checkbox(label="引入來源劇本", value=False)

                    with gr.Tab("轉換報告", id="report"):
                        report_box = gr.Textbox(
                            label="逐行對照報告", lines=20, max_lines=30,
                            interactive=False, elem_classes=["report-area"],
                        )

                    with gr.Tab("使用說明", id="help"):
                        gr.Markdown("""
**轉換操作：**
1. 左欄上傳或貼入來源劇本。KUKA 請先上傳主檔 SRC。
2. 選擇來源品牌和目標品牌。KUKA 可再上傳同一模組的 DAT。換檔、換品牌或修改來源後須重選 DAT。同品牌下載保留主檔原始位元組。
3. 點擊「轉換」按鈕；「檢查」可對中欄做初步文字檢查，結果在轉換報告；未發現問題才開放匯出初步程式。中欄編修或重新轉換後需再檢查。

**對話編修（不需要 Ollama）：**

草稿編修與解釋以中欄行號為準。任何編修都先顯示差異，按「套用」後才更新中欄。
I/O 插入請使用目前目標品牌的訊號：FANUC DI[1]／DO[2]、KUKA $IN[1]／$OUT[2]、YASKAWA IN#(1)／OT#(2)、RUBY I1／O2、ABB 具名訊號（例如 diGripped／doGripper）。輸入用「加等待」，輸出用「加」。指定訊號不代表接線已驗證。
自由問答與追問由設定的 Ollama 模型回答。勾選「引入來源劇本」後，送出時會一併提供目前左欄程式碼，可用於來源與目標對照；不勾選則不再附上左欄全文，先前的對話仍保留。
教點、I/O 與運動設定不由 AI 補值。
「下載原文」保留原文；「下載草稿」儲存中欄草稿文字。「匯出初步程式」輸出標記為未驗證的目標品牌樣板（.txt），不會通過編譯驗證或解鎖正式匯出。

| 指令範例 | 功能 |
|---------|------|
| 把速度降低 30% | 已辨識的數值速度 × 0.7 |
| 把第 5 到 10 行速度降低 50% | 指定行速度修改 |
| 刪除第 5 行 | 刪除指定行 |
| 在第 3 行後加等待 1 秒 | 插入等待 |
| 在第 5 行後加等待 DI[1]==ON | FANUC：等待數位輸入 |
| 在第 8 行後加 DO[2]=OFF | FANUC：設定數位輸出 |
| 解釋第 10 行 | 解釋轉換邏輯 |

**已支援品牌：** """ + " / ".join(f"**{b}**" for b in get_brand_choices()),
                                    elem_classes=["help-scroll"])

        # ══════════════════════
        # 底部狀態列
        # ══════════════════════
        with gr.Row(elem_classes=["status-bar"]):
            status_bar = gr.Textbox(
                value="⏳ 就緒 — 等待輸入劇本",
                label="", interactive=False, scale=4,
                show_label=False,
            )
            ollama_status = gr.Textbox(
                value=(
                    "🟢 Ollama: 已連接" if assistant.check_ollama()
                    else "🟡 Ollama: 未連接（規則式模式）"
                ),
                label="", interactive=False, scale=2,
                show_label=False,
            )

        # ══════════════════════
        # 事件綁定
        # ══════════════════════
        original_file = gr.State(None)
        dat_binding = gr.State(None)
        checked_revision = gr.State(None)
        convert_event = convert_btn.click(
            fn=convert_workspace,
            inputs=[source_script, source_brand, target_brand, original_file, source_v_unit, target_v_unit,
                    dat_file, dat_binding],
            outputs=[target_script, report_box, status_bar, export_file, original_btn, draft_btn, export_btn],
        )
        check_event = check_btn.click(
            fn=check_target_with_diagnostics, inputs=[target_script, target_brand],
            outputs=[report_box, status_bar, assistant_tabs, checked_revision, export_btn, export_file],
        )
        chat_event = send_btn.click(
            fn=versioned_chat, inputs=[chat_input, chatbot, target_script, target_brand, version,
                                    source_script, source_brand, include_source, checked_revision],
            outputs=[chatbot, chat_input, confirm_group, action_desc, target_script, status_bar,
                     report_box, original_btn, draft_btn, export_btn, export_file],
        )
        submit_event = chat_input.submit(
            fn=versioned_chat, inputs=[chat_input, chatbot, target_script, target_brand, version,
                                    source_script, source_brand, include_source, checked_revision],
            outputs=[chatbot, chat_input, confirm_group, action_desc, target_script, status_bar,
                     report_box, original_btn, draft_btn, export_btn, export_file],
        )
        include_source.input(lambda v: ([], gr.skip()) if v == 'V2' else (gr.skip(), []),
                             [version], [chatbot, inactive], cancels=[chat_event, submit_event])
        version.change(swap_chat, [chatbot, inactive],
                      [chatbot, inactive, confirm_group, action_desc, chat_input],
                      cancels=[chat_event, submit_event])
        apply_event = apply_btn.click(
            fn=apply_for_ui, inputs=[target_script, target_brand, checked_revision],
            outputs=[target_script, status_bar, confirm_group, report_box, original_btn, draft_btn, export_btn, export_file],
        )
        cancel_btn.click(
            fn=cancel_action, inputs=[], outputs=[confirm_group],
        )
        export_event = export_btn.click(
            fn=export_template_for_ui, inputs=[target_script, target_brand, checked_revision],
            outputs=[export_file],
        )
        original_event = original_btn.click(fn=original_for_ui, inputs=[target_script, target_brand], outputs=[original_link])
        for control in (source_script, source_brand, target_brand, file_upload):
            control.change(lambda: _download_update(None), inputs=[], outputs=[original_link],
                           cancels=[original_event], queue=False)
        draft_event = draft_btn.click(fn=draft_for_ui, inputs=[target_script, target_brand], outputs=[export_file])
        target_script.input(fn=target_input_for_ui, inputs=[target_script, target_brand],
                            outputs=[target_script, report_box, status_bar, original_btn, draft_btn, export_btn,
                                     export_file, confirm_group, action_desc, checked_revision, target_v_unit],
                            cancels=[export_event, original_event, draft_event, apply_event], queue=False)
        stale_events = [convert_event, check_event, export_event, original_event, draft_event, chat_event, submit_event, apply_event]
        cleared = [target_script, report_box, status_bar, export_file, original_btn, draft_btn,
                   export_btn, confirm_group, action_desc, checked_revision]
        reset_outputs = [*cleared, source_v_unit, target_v_unit]
        unpaired = [*reset_outputs, dat_file, dat_binding]
        file_upload.change(fn=lambda file: (*upload_for_workspace(file), None, None), inputs=[file_upload],
                           outputs=[source_script, source_brand, original_file, *unpaired],
                           cancels=stale_events, queue=False)
        for event in (source_brand.change, target_brand.change, source_script.input):
            event(fn=lambda: (*reset_workspace(), None, None, _download_update(None)), inputs=[],
                  outputs=[*unpaired, original_link], cancels=stale_events, queue=False)
        dat_file.upload(fn=bind_dat, inputs=[dat_file, source_script, source_brand, target_brand],
                        outputs=[*cleared, original_link, dat_binding], cancels=stale_events, queue=False)
        dat_file.clear(fn=lambda: (*invalidate_dat(), None), inputs=[],
                       outputs=[*cleared, original_link, dat_binding], cancels=stale_events, queue=False)
        # Only direct user selections invalidate a draft. Programmatic resets
        # on upload/brand changes already clear the document in the same event.
        for unit in (source_v_unit, target_v_unit):
            unit.input(fn=invalidate_v_unit, inputs=[], outputs=[*cleared, original_link],
                       cancels=stale_events, queue=False)

    return app


def launch(share: bool = False, server_port: int = 7860) -> None:
    app = build_ui()
    app.launch(
        server_name="0.0.0.0",
        server_port=server_port,
        share=share,
        show_error=True,
        head=HEAD_CONTENT,
        css=CSS_TEXT,
    )
