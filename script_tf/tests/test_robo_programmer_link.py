from html.parser import HTMLParser

from ui import app as ui


def test_robo_programmer_is_a_manual_loopback_link(monkeypatch):
    monkeypatch.setattr(ui, '_ollama_badge', lambda: '')
    config = ui.build_ui().config
    header = next(c for c in config['components']
                  if 'class="app-header"' in (c['props'].get('value') or '')
                  and c['type'] == 'html')
    links = []

    class Links(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'a' and attrs.get('class') == 'robo-programmer-link':
                links.append(attrs)

    Links().feed(header['props']['value'])
    assert len(links) == 1 and '開啟 Robo Programmer' in header['props']['value']
    assert links[0]['href'] == 'http://127.0.0.1:4220/'
    assert links[0]['target'] == '_blank'
    assert set(links[0]['rel'].split()) == {'noopener', 'noreferrer'}
    assert 'onclick' not in links[0] and 'ping' not in links[0]
    assert not any(header['id'] in d['inputs'] or any(t[0] == header['id'] for t in d['targets'])
                   for d in config['dependencies'])
