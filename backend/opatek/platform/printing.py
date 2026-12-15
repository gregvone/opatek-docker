"""CUPS adapter for Linux label printing through a configured SMB printer queue."""
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from struct import pack

from PIL import Image, ImageOps


# Framing from a working M100 Windows spool capture. The GS v 0 raster
# command carries the row width in bytes and height in dots.
M100_PREFIX = bytes.fromhex('1f1135001f1123051b4e04061f110a')
M100_RASTER = bytes.fromhex('1d763000')
M100_SUFFIX = bytes.fromhex('1ff005001ff00300')


def _m100_page(page):
    width, height = page.size
    row_bytes = (width + 7) // 8
    if not (1 <= row_bytes <= 48 and 1 <= height <= 559):
        raise PrintError('This stock exceeds the supported M100 raster dimensions.')
    raster = ImageOps.invert(page.convert('L')).convert('1', dither=Image.Dither.NONE)
    return M100_PREFIX + M100_RASTER + pack('<HH', row_bytes, height) + raster.tobytes() + M100_SUFFIX


class PrintError(OSError):
    pass


@dataclass(frozen=True)
class PageGeometry:
    dpi: tuple[int, int]
    sheet: tuple[int, int]
    printable: tuple[int, int]
    offset: tuple[int, int] = (0, 0)

    @property
    def size_mm(self):
        return tuple(round(dots * 25.4 / dpi, 2) for dots, dpi in zip(self.sheet, self.dpi))


def _run(args, *, timeout=20):
    try:
        return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, 'LC_ALL': 'C'})
    except (OSError, subprocess.SubprocessError) as error:
        raise PrintError('The Linux CUPS print queue is unavailable.') from error


@contextmanager
def printer_context(queue, stock):
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', queue):
        raise PrintError('Invalid CUPS queue name.')
    _run(['lpstat', '-p', queue])
    dpi = 203
    width, height = stock.dimensions
    sheet = (round(width * dpi / 25.4), round(height * dpi / 25.4))
    geometry = PageGeometry((dpi, dpi), sheet, sheet)
    yield queue, geometry


def submit_pages(queue, geometry, title, pages, on_start):
    if not pages or any(page.size != geometry.sheet for page in pages):
        raise ValueError('Rendered pages must match the configured printer page size.')
    if any(page.mode not in ('RGB', 'L', '1') for page in pages):
        pages = [page.convert('RGB') for page in pages]
    directory = Path(os.environ.get('TMPDIR', '/tmp'))
    native = os.environ.get('OPATEK_M100_NATIVE', '') != ''
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix='opatek-label-', suffix='.prn' if native else '.pdf', dir=directory,
                                         delete=False) as output:
            temporary = Path(output.name)
            if native:
                for page in pages:
                    output.write(_m100_page(page))
        if native:
            options = ['-o', 'raw']
        else:
            pages[0].save(temporary, format='PDF', resolution=geometry.dpi[0], save_all=True,
                          append_images=pages[1:])
            width_mm, height_mm = geometry.size_mm
            media = f'Custom.{width_mm:g}x{height_mm:g}mm'
            options = ['-o', f'media={media}', '-o', 'print-scaling=none']
        result = _run(['lp', '-d', queue, '-t', title[:120], '-n', '1', *options, str(temporary)], timeout=45)
        match = re.search(r'request id is [^\s]+-(\d+)', result.stdout)
        if not match:
            raise PrintError('CUPS accepted no identifiable print job; check the queue before retrying.')
        job_id = int(match.group(1))
        on_start(job_id)
        return job_id
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def job_status(queue, job_id):
    try:
        result = subprocess.run(['lpstat', '-W', 'not-completed', '-o', f'{queue}-{job_id}'],
                                check=False, capture_output=True, text=True, timeout=10,
                                env={**os.environ, 'LC_ALL': 'C'})
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()[:240]
        completed = subprocess.run(['lpstat', '-W', 'completed', '-o', f'{queue}-{job_id}'],
                                   check=False, capture_output=True, text=True, timeout=10,
                                   env={**os.environ, 'LC_ALL': 'C'})
        if completed.returncode == 0 and completed.stdout.strip():
            return completed.stdout.strip()[:240]
        return None
    except (OSError, subprocess.SubprocessError):
        return None
