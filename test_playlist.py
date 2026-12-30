import subprocess
import unittest
from unittest.mock import patch
import tempfile
import generate_playlist as g


class SignalTests(unittest.TestCase):
    def test_audible_and_silent_mp2(self):
        for sound, expected in [('sine=frequency=440', 'con_sonido_mp2'),
                                ('anullsrc=r=48000', 'muestra_silenciosa_mp2')]:
            data = subprocess.check_output([
                'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=160x90',
                '-f', 'lavfi', '-i', sound, '-t', '1', '-c:v', 'mpeg2video',
                '-c:a', 'mp2', '-f', 'mpegts', 'pipe:1'])
            self.assertEqual(g.decode_sample(data), expected)

    def test_selection(self):
        with tempfile.TemporaryDirectory() as d, patch.object(g, 'OUTPUT', d+'/prev'), \
                patch.object(g, 'SELECTION_REPORT', d+'/report'):
            data = {'silent': (True, 'muestra_silenciosa_aac'),
                    'down': (False, 'sin_segmento'), 'up': (True, 'con_sonido_mp2')}
            entries = [g.Entry('#EXTINF:-1 tvg-id="CanalN.pe@SD",Canal N', [], url)
                       for url in [*data, 'up']]
            with patch.object(g, 'probe_stream', side_effect=lambda e: data[e.url]):
                self.assertEqual([e.url for e in g.choose_best(entries)], ['up'])
                self.assertEqual(entries[2].extra_lines, ['#ALETV-AUDIO:mp2'])
                data['silent'] = (True, 'con_sonido_aac')
                self.assertEqual(g.choose_best(entries)[0].url, 'silent')
                data['silent'] = (False, 'sin_segmento')
                data['up'] = (False, 'sin_segmento')
                with open(g.OUTPUT, 'w') as f:
                    f.write(entries[1].extinf+'\ndown\n')
                self.assertEqual(g.choose_best(entries), [])

    def test_single_signal_and_timeout(self):
        with tempfile.TemporaryDirectory() as d, patch.object(g, 'OUTPUT', d+'/prev'), \
                patch.object(g, 'SELECTION_REPORT', d+'/report'):
            entries = [g.Entry('#EXTINF:-1 tvg-id="Test.br@SD",Test',
                               ['#ALETV-ALT-URL:http://example.org/stale'], url)
                       for url in ['slow', 'fast', 'mute']]
            results = {'slow': (True, 'con_sonido_aac', 14),
                       'fast': (True, 'con_sonido_mp2', 2),
                       'mute': (True, 'muestra_silenciosa_aac', 1)}
            with patch.object(g, 'timed_probe', side_effect=lambda e: results[e.url]):
                chosen = g.choose_best(entries)
                self.assertEqual([e.url for e in chosen], ['fast'])
                self.assertEqual(chosen[0].extra_lines, ['#ALETV-AUDIO:mp2'])

    def test_second_attempt(self):
        with tempfile.TemporaryDirectory() as d, patch.object(g, 'OUTPUT', d+'/prev'), \
                patch.object(g, 'SELECTION_REPORT', d+'/report'):
            e = g.Entry('#EXTINF:-1 tvg-id="Test.pe@SD",Test', [], "url")
            with patch.object(g, 'probe_stream', side_effect=[
                    (False, 'sin_segmento'), (True, 'con_sonido_aac')]):
                self.assertEqual(g.choose_best([e]), [e])

    def test_silent_sample_retry(self):
        e = g.Entry('#EXTINF:-1 tvg-id="Prueba.pe@SD",Prueba', [], "https://example.org/")
        with patch.object(g, '_fetch_piece', side_effect=[
                (200, e.url, b'#EXTM3U\n#EXTINF:3,\nx.ts\n#EXTINF:3,\ny.ts'),
                (200, e.url, b'A'*1000), (200, e.url, b'B'*1000)]), \
                patch.object(g, 'decode_sample', side_effect=['muestra_silenciosa_mp2', 'con_sonido_mp2']):
            self.assertEqual(g.probe_stream(e), (True, 'con_sonido_mp2'))

    def test_wrong_backups(self):
        for channel, path in [('ATVPlus', 'ATV'), ('TVPeru', 'VIVA-TV')]:
            row = g.Entry(f'#EXTINF:-1 tvg-id="{channel}.pe",TV', [], f'https://example.org/{path}/x')
            self.assertTrue(g.apparently_wrong_channel(row))

    def test_reject_html_instead_of_media(self):
        e = g.Entry('#EXTINF:-1 tvg-id="CanalN.pe",Canal N', [], 'https://example.org/')
        with patch.object(g, '_fetch_piece', side_effect=[
                (200, e.url, b'#EXTM3U\n#EXTINF:5,\n1.ts'), (200, e.url, b'<html>' * 100)]):
            self.assertFalse(g.probe_stream(e)[0])


if __name__ == '__main__':
    unittest.main()
