"""Bounded, non-streaming Chat Completions adapter. No retries or redirects."""
import http.client
import json
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

from .ai_connections import AiError, base_url

BODY_LIMIT = 65536
OUTPUT_LIMIT = 4000


class RequestControl:
    """Interrupt connected I/O, including a response owned by HTTPResponse.

    Python's OS DNS resolver cannot be interrupted here. An expired resolution/
    connect is checked before sending any request or credentials. Connection and
    TLS setup also retain their socket timeout.
    """
    def __init__(self):
        self.stopped = threading.Event()
        self._lock = threading.Lock()
        self._socket = None

    @staticmethod
    def _shutdown(sock):
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def bind(self, sock):
        with self._lock:
            self._socket = sock
            stopped = self.stopped.is_set()
        if stopped:
            self._shutdown(sock)
        self.check()

    def cancel(self):
        self.stopped.set()
        with self._lock:
            sock = self._socket
        self._shutdown(sock)

    def unbind(self):
        with self._lock:
            self._socket = None

    def check(self):
        if self.stopped.is_set():
            raise TimeoutError()


def validate_messages(messages):
    if not isinstance(messages, list) or not 1 <= len(messages) <= 12:
        raise AiError('validation', '대화는 최대 12개 메시지까지예요. 대화를 지운 뒤 다시 시도하세요')
    total = 0
    for index, message in enumerate(messages):
        if (not isinstance(message, dict) or set(message) != {'role','content'}
                or message['role'] != ('user' if index % 2 == 0 else 'assistant')
                or not isinstance(message['content'], str) or not message['content'].strip()
                or len(message['content']) > (2000 if index % 2 == 0 else OUTPUT_LIMIT)
                or '\x00' in message['content']):
            raise AiError('validation', '메시지 형식이 올바르지 않아요. 사용자 입력은 최대 2000자, 모델 응답은 최대 4000자예요')
        total += len(message['content'])
    if total > 12000 or messages[-1]['role'] != 'user':
        raise AiError('validation', '대화가 너무 길거나 순서가 올바르지 않아요. 대화를 지운 뒤 다시 시도하세요')
    return messages


class CompatibleClient:
    def __init__(self, timeout=15):
        self.timeout = timeout
        self._gate = threading.BoundedSemaphore(2)

    def complete(self, config, messages, *, max_tokens=512, cancel=None):
        validate_messages(messages)
        if not self._gate.acquire(blocking=False):
            raise AiError('busy', 'AI 요청이 진행 중이에요. 잠시 후 다시 시도하세요', 429)
        connection = response = watchdog = None
        control = cancel if cancel is not None else RequestControl()
        try:
            control.check()
            url = urlsplit(base_url(config['base_url']))
            cls = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
            connection = cls(url.hostname, url.port, timeout=self.timeout)
            deadline = time.monotonic() + self.timeout
            watchdog = threading.Timer(self.timeout,control.cancel)
            watchdog.daemon = True
            watchdog.start()
            body = json.dumps({'model':config['model'], 'messages':messages, 'stream':False,
                               'max_tokens':max_tokens}, ensure_ascii=False).encode('utf-8')
            headers = {'Content-Type':'application/json', 'Accept':'application/json'}
            if config['auth_mode'] == 'bearer':
                headers['Authorization'] = 'Bearer ' + config['api_key']
            connection.connect()
            # getresponse() may transfer this socket to HTTPResponse (and clear
            # connection.sock), so retain the actual socket before parsing headers.
            control.bind(connection.sock)
            if time.monotonic() >= deadline:
                raise TimeoutError()
            connection.request('POST', (url.path.rstrip('/') or '') + '/chat/completions', body, headers)
            response = connection.getresponse()
            control.check()
            if response.status != 200:
                code, message = {
                    401:('auth','API Key가 유효하지 않거나 아직 개통되지 않았어요'),
                    403:('forbidden','제공업체가 접근을 거부했어요. 모델 권한을 확인하세요'),
                    404:('not_found','모델 또는 API 경로가 없어요. Base URL과 Model ID를 확인하세요'),
                    429:('rate_limit','제공업체의 요청 제한에 걸렸거나 잔액이 부족해요. 잠시 후 확인하세요'),
                }.get(response.status, ('redirect','제공업체의 리디렉션을 거부했어요. 최종 API 주소를 입력하세요')
                      if 300 <= response.status < 400 else ('provider','제공업체 요청에 실패했어요'))
                raise AiError(code,message,502)
            parts, size = [], 0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                control.check()
                part = response.read1(min(8192, BODY_LIMIT + 1 - size))
                control.check()
                if not part:
                    break
                parts.append(part)
                size += len(part)
                if size > BODY_LIMIT:
                    raise AiError('oversize','제공업체 응답이 너무 커요',502)
            try:
                data = json.loads(b''.join(parts))
                result = data['choices'][0]['message']['content']
                if not isinstance(result,str) or not result.strip():
                    raise ValueError()
            except (ValueError, TypeError, KeyError, IndexError, RecursionError):
                raise AiError('malformed','제공업체가 유효한 텍스트 응답을 보내지 않았어요',502) from None
            if len(result) > OUTPUT_LIMIT:
                raise AiError('oversize','제공업체 응답 텍스트가 너무 길어요',502)
            control.check()
            key = config.get('api_key')
            return result.replace(key,'[숨김]') if key else result
        except socket.gaierror:
            if control.stopped.is_set():
                raise AiError('timeout','AI 요청 시간이 초과됐거나 취소됐어요. 잠시 후 다시 시도하세요',504) from None
            raise AiError('dns','제공업체 주소를 찾을 수 없어요. 네트워크와 Base URL을 확인하세요',502) from None
        except ssl.SSLError:
            if control.stopped.is_set():
                raise AiError('timeout','AI 요청 시간이 초과됐거나 취소됐어요. 잠시 후 다시 시도하세요',504) from None
            raise AiError('tls','제공업체의 HTTPS 인증서 또는 TLS 연결에 실패했어요',502) from None
        except (TimeoutError, socket.timeout):
            raise AiError('timeout','AI 요청 시간이 초과됐어요. 잠시 후 다시 시도하세요',504) from None
        except (OSError, http.client.HTTPException):
            if control.stopped.is_set():
                raise AiError('timeout','AI 요청 시간이 초과됐거나 취소됐어요. 잠시 후 다시 시도하세요',504) from None
            raise AiError('provider','제공업체에 연결할 수 없어요. 서비스와 네트워크를 확인하세요',502) from None
        finally:
            if watchdog:
                watchdog.cancel()
            control.unbind()
            try:
                if response:
                    response.close()
                if connection:
                    connection.close()
            finally:
                self._gate.release()
