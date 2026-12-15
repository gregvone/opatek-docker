"""Optional read-only AC Infinity cloud connection and background sampling."""
import http.client
import json
import math
import os
import time
from dataclasses import dataclass, replace
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread
from urllib.parse import urlencode
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy.exc import SQLAlchemyError

from opatek.persistence.database import StaleSetting, StorageUnavailable
from opatek.services.boom_room import save_reading

HOST = 'www.acinfinityserver.com'
DEFAULT_INTERVAL = 60


class CloudError(ValueError):
    pass


class SignIn(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    email: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)


class ConnectionOption(BaseModel):
    model_config = ConfigDict(extra='forbid')
    controller_id: str = Field(min_length=1, max_length=100)
    interval: int = Field(strict=True, ge=30, le=900)
    setup_id: str | None = Field(default=None, max_length=36)


class EquipmentOptions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    controller_id: str = Field(min_length=1, max_length=100)
    fan_port: int | None = Field(ge=1, le=32, strict=True)
    humidifier_port: int | None = Field(ge=1, le=32, strict=True)

    @model_validator(mode='after')
    def separate_ports(self):
        if self.fan_port is not None and self.fan_port == self.humidifier_port:
            raise ValueError('Choose separate ports for the fan and humidifier.')
        return self


def cloud_post(path, fields, token=None):
    # The vendor protocol is documented by the community AC Infinity integration.
    # Use the fixed HTTPS host and do not follow redirects or use system proxies.
    headers = {'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': 'okhttp/4.12.0'}
    if token:
        headers['token'] = token
    connection = http.client.HTTPSConnection(HOST, timeout=5)
    try:
        connection.request('POST', path, urlencode(fields), headers)
        response = connection.getresponse()
        if response.status != 200:
            raise CloudError('AC Infinity connection unavailable.')
        body = json.loads(response.read(2_000_000))
        if not isinstance(body, dict) or 'code' not in body:
            raise CloudError('AC Infinity returned an unexpected response.')
        if body['code'] != 200:
            if path.endswith('appUserLogin'):
                raise CloudError('AC Infinity did not accept the sign-in. Check your app account details.')
            raise CloudError('AC Infinity could not read the controller. Check the connection or sign in again.')
        return body.get('data')
    except (OSError, ValueError, http.client.HTTPException) as error:
        if isinstance(error, CloudError):
            raise
        raise CloudError('AC Infinity connection unavailable.') from None
    finally:
        connection.close()


def sign_in(body):
    data = cloud_post('/api/user/appUserLogin', {
        'appEmail': body.email.strip(), 'appPasswordl': body.password.get_secret_value()[:25],
    })
    token = data.get('appId') if isinstance(data, dict) else None
    if isinstance(token, (str, int)) and str(token).isascii() and str(token).isalnum():
        return str(token)
    raise CloudError('AC Infinity returned an unexpected sign-in response.')


def controllers(token):
    devices = cloud_post('/api/user/devInfoListAll', {'userId': token}, token)
    if not isinstance(devices, list):
        raise CloudError('AC Infinity returned an unexpected controller list.')
    return {str(device['devId']): device for device in devices
            if isinstance(device, dict) and device.get('devId') is not None}


def device_property(device, key):
    value = device.get(key)
    info = device.get('deviceInfo')
    return info.get(key) if value is None and isinstance(info, dict) else value


def read_sensor(device):
    online = device_property(device, 'online')
    if online not in (1, '1'):
        raise CloudError('The AC Infinity controller is offline.')
    try:
        temperature = float(device_property(device, 'temperature')) / 100
        humidity = float(device_property(device, 'humidity')) / 100
    except (TypeError, ValueError, OverflowError):
        raise CloudError('The controller did not return temperature and humidity.') from None
    if not math.isfinite(temperature) or not -100 <= temperature <= 150 or not 0 <= humidity <= 100:
        raise CloudError('The controller returned an invalid reading.')
    return temperature, humidity


def reported_vpd(device):
    try:
        vpd = float(device_property(device, 'vpdnums')) / 100
    except (TypeError, ValueError, OverflowError):
        return None
    return vpd if 0 <= vpd <= 100 else None


def integer_setting(value, minimum, maximum):
    if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 2):
        number = int(value)
        if minimum <= number <= maximum:
            return number
    return None


def port_data(device):
    items = device_property(device, 'ports')
    if not isinstance(items, list):
        return {}
    return {port: item for item in items if isinstance(item, dict)
            and (port := integer_setting(item.get('port'), 1, 32)) is not None}


def equipment_readings(ports, config):
    readings = []
    for role, port in (('fan', config.fan_port), ('humidifier', config.humidifier_port)):
        if port is None:
            continue
        item = ports.get(port, {})
        online = integer_setting(item.get('online'), 0, 1)
        running = integer_setting(item.get('loadState'), 0, 1) if online == 1 else None
        level = integer_setting(item.get('speak'), 0, 10) if online == 1 else None
        readings.append((role, port, online, running, level))
    return readings


@dataclass(frozen=True)
class Connection:
    token: str
    controller_id: str
    name: str
    interval: int
    fan_port: int | None = None
    humidifier_port: int | None = None


class DockerSecretStore:
    """AES-GCM credential store keyed by a separately mounted Docker secret."""
    MAGIC = b'OPATEKAI-v1'
    AAD = b'Opa TEK AC Infinity v1'

    def __init__(self, root, secret_path='/run/secrets/ac_infinity_key'):
        self.root = root
        self.path = root / 'runtime' / 'ac-infinity.enc'
        self.secret_path = secret_path

    def _cipher(self):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        try:
            with open(self.secret_path, 'rb') as source:
                key = source.read(33)
        except OSError:
            raise StorageUnavailable('Mount the AC Infinity encryption key as a Docker secret, then configure the connection again.') from None
        if len(key) != 32:
            raise StorageUnavailable('The AC Infinity Docker secret must contain exactly 32 random bytes.')
        return AESGCM(key)

    def load(self):
        try:
            payload = self.path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            if not payload.startswith(self.MAGIC) or len(payload) < len(self.MAGIC) + 12 + 16:
                raise ValueError
            nonce = payload[len(self.MAGIC):len(self.MAGIC) + 12]
            raw = self._cipher().decrypt(nonce, payload[len(self.MAGIC) + 12:], self.AAD)
            return Connection(**json.loads(raw))
        except Exception:
            raise StorageUnavailable('The saved AC Infinity connection cannot be decrypted. Check the mounted key and sign in again.') from None

    def save(self, config):
        if config is None:
            self.path.unlink(missing_ok=True)
            return
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        cipher = self._cipher()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        nonce = os.urandom(12)
        encrypted = self.MAGIC + nonce + cipher.encrypt(nonce, json.dumps(vars(config)).encode('utf-8'), self.AAD)
        staging = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, suffix='.part', delete=False) as file:
                staging = file.name
                os.chmod(staging, 0o600)
                file.write(encrypted)
                file.flush()
                os.fsync(file.fileno())
            os.replace(staging, self.path)
        finally:
            if staging and os.path.exists(staging):
                os.unlink(staging)


def controller_name(device):
    return str(device.get('devName') or 'AC Infinity controller')[:160]


class Monitor:
    def __init__(self, database, store=None):
        self.database = database
        self.store = store or DockerSecretStore(database.root)
        self.lock = Lock()
        self.wake = Event()
        self.stop = Event()
        self.thread = Thread(target=self.run, daemon=True, name='boom-room-monitor')
        self.setup = None
        self.config = None
        self.problem = None
        self.status = 'disconnected'
        self.interrupted = False
        self.ports = []
        try:
            self.config = self.store.load()
            if self.config:
                self.status = 'waiting'
        except Exception:
            self.status = 'unavailable'
            self.problem = 'The saved AC Infinity connection could not be opened. Sign in again.'

    def describe(self):
        with self.lock:
            config = self.config
            return {'status': self.status, 'message': self.problem,
                    'controller': {'id': config.controller_id, 'name': config.name} if config else None,
                    'interval': config.interval if config else DEFAULT_INTERVAL,
                    'ports': list(self.ports),
                    'fan_port': config.fan_port if config else None,
                    'humidifier_port': config.humidifier_port if config else None}

    def discover(self, body):
        token = sign_in(body)
        found = controllers(token)
        setup_id = str(uuid4())
        with self.lock:
            self.setup = (setup_id, time.monotonic() + 300, token, found)
        return {'setup_id': setup_id, 'controllers': [
            {'id': identifier, 'name': controller_name(device)} for identifier, device in found.items()
        ]}

    def save(self, body):
        with self.lock:
            current = self.config
            if body.setup_id is None:
                if current is None or body.controller_id != current.controller_id:
                    raise StaleSetting('Sign in and choose a controller.')
                config = replace(current, interval=body.interval)
            else:
                setup = self.setup
                if not setup or setup[0] != body.setup_id or time.monotonic() >= setup[1]:
                    raise StaleSetting('The controller list expired. Sign in again.')
                found = setup[3].get(body.controller_id)
                if found is None:
                    raise StaleSetting('Choose a discovered controller.')
                config = (replace(current, token=setup[2], name=controller_name(found), interval=body.interval)
                          if current and current.controller_id == body.controller_id
                          else Connection(setup[2], body.controller_id, controller_name(found), body.interval))
            self.change(config)
        return self.describe()

    def map_equipment(self, body):
        with self.lock:
            config = self.config
            if config is None or config.controller_id != body.controller_id:
                raise StaleSetting('The selected controller changed. Reload the integration settings.')
            self.change(replace(config, fan_port=body.fan_port, humidifier_port=body.humidifier_port))
        return self.describe()

    def disconnect(self):
        with self.lock:
            self.change(None)
        return self.describe()

    def change(self, config):
        try:
            self.store.save(config)
        except Exception:
            raise StorageUnavailable('The AC Infinity connection could not be saved.') from None
        if not config or not self.config or config.controller_id != self.config.controller_id:
            self.ports = []
        self.config = config
        self.setup = None
        self.interrupted = True
        self.problem = None
        self.status = 'waiting' if config else 'disconnected'
        self.wake.set()

    def test(self):
        with self.lock:
            if self.config is None:
                raise StaleSetting('Connect an AC Infinity controller first.')
            self.status, self.problem = 'waiting', None
            self.wake.set()
        return self.describe()

    def collect(self, config):
        try:
            device = controllers(config.token).get(config.controller_id)
            if device is None:
                raise CloudError('The selected controller is missing from the AC Infinity account.')
            reading = read_sensor(device)
            ports = port_data(device)
        except CloudError as error:
            with self.lock:
                if self.config is config:
                    self.status, self.problem, self.interrupted = 'unavailable', str(error), True
            return
        with self.lock:
            if self.config is not config or self.stop.is_set():
                return
            try:
                save_reading(self.database, config.controller_id, *reading, config.interval, self.interrupted,
                             controller_vpd=reported_vpd(device), equipment=equipment_readings(ports, config))
            except (StorageUnavailable, SQLAlchemyError):
                self.status = 'unavailable'
                self.problem = 'Opa TEK could not save the reading. It will try again.'
                self.interrupted = True
                return
            self.ports = [{'port': port, 'name': str(item.get('portName') or '')[:100]}
                          for port, item in sorted(ports.items())]
            self.status, self.problem, self.interrupted = 'connected', None, False

    def run(self):
        while not self.stop.is_set():
            self.wake.clear()
            with self.lock:
                config = self.config
            if config:
                self.collect(config)
            self.wake.wait(config.interval if config else None)

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join(timeout=6)
