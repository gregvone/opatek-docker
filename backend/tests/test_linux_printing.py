from types import SimpleNamespace
from pathlib import Path

from PIL import Image

from opatek.platform import printing
from opatek.services.labels import Stock


def test_cups_adapter_builds_exact_size_pdf_and_returns_job_id(tmp_path, monkeypatch):
    monkeypatch.setenv('TMPDIR', str(tmp_path))
    calls = []
    started = []

    def run(args, **kwargs):
        calls.append(args)
        if args[0] == 'lpstat':
            return SimpleNamespace(stdout='printer M100 is idle')
        pdf = Path(args[-1])
        assert pdf.read_bytes().startswith(b'%PDF-')
        return SimpleNamespace(stdout='request id is M100-42 (1 file(s))')

    monkeypatch.setattr(printing, '_run', run)
    with printing.printer_context('M100', Stock()) as (queue, geometry):
        assert queue == 'M100'
        assert geometry.dpi == (203, 203)
        assert geometry.size_mm == (40.04, 30.03)
        identifier = printing.submit_pages(queue, geometry, 'Test label',
                                           [Image.new('RGB', geometry.sheet, 'white')], started.append)

    assert identifier == 42 and started == [42]
    assert calls[0] == ['lpstat', '-p', 'M100']
    assert calls[1][0:6] == ['lp', '-d', 'M100', '-t', 'Test label', '-n']
    assert f'media=Custom.{geometry.size_mm[0]:g}x{geometry.size_mm[1]:g}mm' in calls[1]
    assert '-o' in calls[1] and 'print-scaling=none' in calls[1]
    assert list(tmp_path.iterdir()) == []


def test_cups_adapter_rejects_unidentifiable_job_without_silent_retry(tmp_path, monkeypatch):
    monkeypatch.setenv('TMPDIR', str(tmp_path))
    monkeypatch.setattr(printing, '_run', lambda *_args, **_kwargs: SimpleNamespace(stdout='submitted'))
    calls = []
    try:
        printing.submit_pages('M100', printing.PageGeometry((203, 203), (320, 240), (320, 240)),
                              'Test label', [Image.new('RGB', (320, 240), 'white')], calls.append)
    except printing.PrintError as error:
        assert 'check the queue before retrying' in str(error)
    else:
        raise AssertionError('CUPS output without a job ID must remain an uncertain print outcome.')
    assert calls == []
