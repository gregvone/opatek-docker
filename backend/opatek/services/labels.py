"""Build a label once for preview and keep the rendered history for reprints."""

import json
from base64 import b64encode
from datetime import date
from hashlib import sha256
from io import BytesIO
from uuid import UUID

import qrcode
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from opatek.platform.printing import PrintError, job_status as cups_job_status, printer_context, submit_pages
from opatek.persistence.database import StaleSetting
from opatek.services import cultures, grows
from opatek.services.collection import stamp
from opatek.services.record_links import physical_record_kind


TEMPLATE_VERSION = 3
M100_DPI = 203


class Stock(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    width: float = Field(default=40, ge=30, le=120)
    height: float = Field(default=30, ge=25, le=120)
    orientation: str = 'portrait'
    margin: float = Field(default=2, ge=1, le=5)
    offset_x: float = Field(default=0, ge=-4, le=4)
    offset_y: float = Field(default=0, ge=-4, le=4)

    @model_validator(mode='after')
    def validate_layout(self):
        if self.orientation not in ('portrait', 'landscape'):
            raise ValueError('Choose portrait or landscape.')
        if abs(self.offset_x) > self.margin or abs(self.offset_y) > self.margin:
            raise ValueError('Keep alignment offsets within the stock margin.')
        return self

    @property
    def dimensions(self):
        return (self.width, self.height) if self.orientation == 'portrait' else (self.height, self.width)

    @property
    def name(self):
        return f'{self.width:g} × {self.height:g} mm · {self.orientation}'


class LabelRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    record_ids: list[UUID] = Field(min_length=1, max_length=100)
    copies: int = Field(default=1, ge=1, le=5)
    purpose: str = 'initial'
    reason: str = Field(default='', max_length=300)
    previous_job: UUID | None = None
    preview_hash: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')

    @model_validator(mode='after')
    def validate_request(self):
        if self.purpose not in ('initial', 'extra', 'replacement', 'direct'):
            raise ValueError('Choose a valid label print action.')
        if len(set(self.record_ids)) != len(self.record_ids):
            raise ValueError('Select each saved record only once.')
        if self.previous_job and self.purpose not in ('extra', 'replacement'):
            raise ValueError('Choose extra copy or replacement to reuse a previous layout.')
        return self


def selected_stock(database):
    active, _, revision = stock_profiles(database)
    return active, revision


def stock_profiles(database):
    default = Stock()
    value, revision = database.get_setting('labels', 'active_stock', None)
    if value is None:
        return default, [default], revision
    stored = [Stock.model_validate(stock) for stock in value['profiles']]
    return Stock.model_validate(value['active']), stored, revision


def save_stock(database, stock, revision):
    _, profiles, _ = stock_profiles(database)
    saved = {profile.name: profile.model_dump() for profile in profiles}
    saved[stock.name] = stock.model_dump()
    return database.set_setting('labels', 'active_stock', {'active': stock.model_dump(), 'profiles': list(saved.values())}, revision)


def strain_lines(draw, value, font, width):
    remaining = ' '.join(value.split())
    lines = []
    while remaining:
        end = len(remaining)
        while draw.textlength(remaining[:end], font=font) > width:
            end -= 1
        if end < len(remaining) and remaining[end] != ' ':
            word_break = remaining.rfind(' ', 0, end)
            if word_break != -1:
                end = word_break
        lines.append(remaining[:end])
        remaining = remaining[end:].lstrip()
    return lines


def rotated_label_text(item, width, height):
    panel = Image.new('RGB', (width, height), 'white')
    draw = ImageDraw.Draw(panel)
    try:
        creation_date = date.fromisoformat(item['created_at'][:10]).strftime('%m-%d-%y')
    except ValueError:
        creation_date = ''
    date_font = ImageFont.load_default(size=26)
    date_height = 26 if creation_date else 0
    gap = 8 if creation_date else 0
    stroke_width = 1
    text_width = width - 4
    for size in range(44, 9, -1):
        font = ImageFont.load_default(size=size)
        lines = strain_lines(draw, item['strain_name'], font, text_width)
        line_height = size + 4
        max_lines = (height - date_height - gap) // line_height
        if len(lines) <= max_lines:
            break
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        final_line = lines[-1]
        while draw.textlength(final_line + '\u2026', font=font) > text_width:
            final_line = final_line[:-1]
        lines[-1] = final_line.rstrip() + '\u2026'
    text_height = len(lines) * line_height + gap + date_height
    y = (height - text_height) // 2
    for line in lines:
        draw.text((width // 2, y), line, font=font, fill='black', anchor='mt', stroke_width=stroke_width)
        y += line_height
    if creation_date:
        draw.text((width // 2, y + gap), creation_date, font=date_font, fill='black', anchor='mt')
    return panel.transpose(Image.Transpose.ROTATE_90)


def label_png(item, url, stock):
    dots = lambda millimeters: round(millimeters * M100_DPI / 25.4)
    width, height = map(dots, stock.dimensions)
    edge = dots(stock.margin)
    dx, dy = dots(stock.offset_x), dots(stock.offset_y)
    label = Image.new('RGB', (width, height), 'white')
    code = qrcode.QRCode(box_size=1, border=4)
    code.add_data(url)
    qr = code.make_image().get_image().convert('RGB')
    scale = min((height - 2 * edge) // qr.width, (width - 2 * edge - 92) // qr.width)
    if scale < 3:
        raise ValueError('This stock is too small for a reliably sized QR and label text.')
    qr = qr.resize((qr.width * scale, qr.height * scale), Image.Resampling.NEAREST)
    label.paste(qr, (edge + dx, (height - qr.height) // 2 + dy))
    x = edge + dx + qr.width + 4
    space = width - edge + dx - x
    label.paste(rotated_label_text(item, height - 2 * edge, space), (x, edge + dy))
    data = BytesIO()
    label.save(data, format='PNG')
    return data.getvalue()


def label_pages(database, request, stock, origin):
    pages = []
    for identifier in map(str, request.record_ids):
        kind = physical_record_kind(database, identifier)
        if kind is None:
            raise KeyError('Saved physical record not found.')
        read = cultures.get_culture if kind == 'culture' else grows.get_container
        item = read(database, identifier)
        with database.engine.connect() as connection:
            url = f'{origin}/r/{identifier}'
            if request.purpose != 'direct':
                url = connection.execute(text('SELECT url FROM label_link WHERE record_id=:id'),
                                         {'id': identifier}).scalar_one_or_none() or url
            if request.previous_job:
                previous = connection.execute(text('''
                    SELECT p.png, j.stock, j.request FROM label_job_page p JOIN label_job j ON j.id=p.job_id
                    WHERE p.job_id=:job AND p.record_id=:record
                '''), {'job': str(request.previous_job), 'record': identifier}).first()
                if previous is None or Stock.model_validate_json(previous.stock) != stock:
                    raise StaleSetting('Load the original saved stock profile to reuse that layout.')
                previous_origin = json.loads(previous.request).get('_qr_origin')
                if previous_origin and url != f'{previous_origin}/r/{identifier}':
                    raise StaleSetting('The saved label uses another Opa TEK URL. Use Print labels for the current address.')
                pages.append((identifier, url, previous.png))
                continue
            item['created_at'] = connection.execute(text('SELECT created_at FROM record WHERE id=:id'),
                                                    {'id': identifier}).scalar_one()
        pages.append((identifier, url, label_png(item, url, stock)))
    return pages


def material_name(kind, item):
    if kind == 'container':
        return 'Fruiting container'
    name = item['culture_type']
    if item.get('syringe_content'):
        return 'Spore syringe' if item['syringe_content'] == 'spores' else 'Culture syringe'
    if name == 'spawn':
        return f"Spawn {item['form'].lower()}"
    return {'agar': 'Agar plate', 'liquid': 'Liquid culture jar', 'slant': 'Culture slant',
            'spores': 'Spore print'}.get(name, item['form'])


def preview_labels(database, request, origin):
    stock, _ = selected_stock(database)
    pages = label_pages(database, request, stock, origin)
    return {'stock': stock.model_dump(), 'items': [
        {'id': identifier, 'image': 'data:image/png;base64,' + b64encode(png).decode('ascii')}
        for identifier, _url, png in pages
    ], 'preview_hash': layout_hash(stock, pages)}


def layout_hash(stock, pages):
    digest = sha256(stock.model_dump_json().encode('utf-8'))
    for identifier, _url, png in pages:
        digest.update(identifier.encode('ascii'))
        digest.update(sha256(png).digest())
    return digest.hexdigest()


def saved_job(connection, identifier, *, fingerprint=None):
    job = connection.execute(text('SELECT * FROM label_job WHERE id=:id'), {'id': identifier}).mappings().first()
    if job is None:
        return None
    if fingerprint is not None and job['request_fingerprint'] != fingerprint:
        raise StaleSetting('This print request already belongs to different labels.')
    result = dict(job)
    del result['request_fingerprint']
    result['request'] = json.loads(job['request'])
    result['stock'] = json.loads(job['stock'])
    return result


def job_status(database, identifier):
    with database.engine.connect() as connection:
        result = saved_job(connection, str(identifier))
    if result is not None and result['state'] == 'queued' and result.get('spool_job_id') is not None:
        result['queue_status'] = cups_job_status('M100', result['spool_job_id'])
    return result


def history(database, identifier):
    with database.engine.connect() as connection:
        ids = connection.execute(text('''
            SELECT p.job_id FROM label_job_page p JOIN label_job j ON j.id=p.job_id WHERE p.record_id=:id
            ORDER BY j.created_at DESC LIMIT 30
        '''), {'id': str(identifier)}).scalars().all()
        return [saved_job(connection, job) for job in ids]


def update_job(database, identifier, state, spool_job_id=None, spool_status=None, message=None):
    with database.write() as connection:
        connection.execute(text('''
            UPDATE label_job SET state=:state, updated_at=:now, spool_job_id=COALESCE(:spool_id, spool_job_id),
                spool_status=:spool_status, message=:message WHERE id=:id
        '''), {'id': identifier, 'state': state, 'now': stamp(), 'spool_id': spool_job_id,
               'spool_status': spool_status, 'message': message})
        return saved_job(connection, identifier)


def print_labels(database, identifier, request, origin):
    job_id = str(identifier)
    payload = request.model_dump(mode='json')
    signature = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    fingerprint = sha256(signature.encode('utf-8')).hexdigest()
    with database.engine.connect() as connection:
        existing = saved_job(connection, job_id, fingerprint=fingerprint)
    if existing is not None:
        return existing

    if not origin:
        raise StaleSetting('Verify and confirm the permanent Opa TEK URL in Settings before printing record labels.')
    stock, _ = selected_stock(database)
    pages = label_pages(database, request, stock, origin)
    if any(url != f'{origin}/r/{record_id}' for record_id, url, _ in pages):
        raise StaleSetting('An existing label uses another Opa TEK URL. Restore that URL before reprinting this record.')
    if request.purpose == 'direct':
        payload['_qr_origin'] = origin
    receipt_request = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    if request.preview_hash and request.preview_hash != layout_hash(stock, pages):
        raise StaleSetting('The label layout changed. Preview again before printing.')
    with database.write() as connection:
        existing = saved_job(connection, job_id, fingerprint=fingerprint)
        if existing is not None:
            return existing
        for record_id, url, _ in pages:
            if not connection.exec_driver_sql('SELECT 1 FROM record WHERE id=?', (record_id,)).first():
                raise KeyError('Saved physical record not found.')
            last = connection.execute(text('SELECT url FROM label_link WHERE record_id=:id'),
                                      {'id': record_id}).scalar_one_or_none()
            if request.purpose != 'direct' and last and last != url:
                raise StaleSetting('The permanent label URL changed. Preview the record again.')
            if request.purpose == 'initial' and connection.execute(text('''
                SELECT 1 FROM label_job_page p JOIN label_job j ON j.id=p.job_id
                WHERE p.record_id=:record AND j.state NOT IN ('failed', 'stock_mismatch') LIMIT 1
            '''), {'record': record_id}).scalar_one_or_none():
                raise StaleSetting('This record already has a print request. Choose extra copy or replacement.')
        connection.execute(text('''
            INSERT INTO label_job (id, request, stock, template_version, state, created_at, updated_at,
                                   request_fingerprint, original_page_count)
            VALUES (:id, :request, :stock, :version, 'submitting', :now, :now, :fingerprint, :page_count)
        '''), {'id': job_id, 'request': receipt_request, 'stock': stock.model_dump_json(),
               'version': TEMPLATE_VERSION, 'now': stamp(), 'fingerprint': fingerprint,
               'page_count': len(pages) * request.copies})
        for sequence, (record_id, url, png) in enumerate(pages):
            connection.execute(text('INSERT OR IGNORE INTO label_link (record_id,url) VALUES (:record,:url)'),
                               {'record': record_id, 'url': url})
            connection.execute(text('''
                INSERT INTO label_job_page (job_id, sequence, record_id, png) VALUES (:job,:sequence,:record,:png)
            '''), {'job': job_id, 'sequence': sequence, 'record': record_id, 'png': png})

    attempted = False
    try:
        with printer_context('M100', stock) as (handle, geometry):
            if geometry.dpi != (M100_DPI, M100_DPI) or any(abs(a - b) > 0.5 for a, b in zip(geometry.size_mm, stock.dimensions)):
                return update_job(database, job_id, 'stock_mismatch',
                                  message='Load the selected stock and set the matching media in the CUPS M100 queue.')
            images = []
            for _, _, png in pages:
                with Image.open(BytesIO(png)) as page:
                    image = page.copy()
                images.extend([image] * request.copies)
            attempted = True
            cups_id = submit_pages(handle, geometry, f'OpaTEK labels {job_id}', images,
                                   lambda job: update_job(database, job_id, 'submitting', spool_job_id=job))
            return update_job(database, job_id, 'queued', spool_job_id=cups_id,
                              message='CUPS accepted the job. Check the M100 queue for final status.')
    except (OSError, PrintError):
        if attempted:
            return update_job(database, job_id, 'outcome_unknown', message='CUPS could not confirm the output. Check the M100 queue before reprinting.')
        return update_job(database, job_id, 'failed', message='Could not reach the configured CUPS M100 queue. Check CUPS, Samba, and the printer share.')
