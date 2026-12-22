"""LLM 프롬프트에 들어가는 비밀번호 같은 비밀 값을 정해진 토큰으로 가리는 모듈.

What is masked, and only this:

* the password of URL user info (``scheme://user:PASSWORD@``), the value of a secret-named URL parameter after
  ``?`` / ``&`` / ``;`` inside a token holding ``://`` (``sbmig.kb.redact._PARAM_RE``: ``?password=``,
  ``;password=``) and the password of an Oracle thin URL (``jdbc:oracle:thin:user/PASSWORD@``), in any text
  (:func:`mask_text`, applied to every message in ``LLMFixer._call``);
* the VALUE of a key whose name says secret (``sbmig.kb.redact.Redactor.is_secret_key``: ``password``,
  ``passwd``, ``pwd``, ``secret``, ``token``, ``api-key``, ``private-key``, ``credential`` …, plus the exact
  names of ``SECRET_KEY_NAMES`` such as ``sonar.login``) in settings files (``.properties``, ``.yml``,
  ``.yaml``) and XML (``.xml``: poms, Maven settings, Spring XML; in XML also the text of an element whose
  ``key`` / ``name`` / ``property`` attribute is secret, ``<prop key="db.password">x</prop>``, and ``K=V`` lines
  inside ``<value>`` / ``<props>`` text, CDATA included; a ``;``-separated ``Key=Value`` part of an attribute value
  or element text whose key is secret, ``Password=x;``; the literal value of a ``property`` / ``constructor-arg`` /
  ``entry`` or ``p:`` / ``c:`` attribute whose name holds password, passwd, pwd, secret, credential(s) or
  passphrase anywhere among its words, or is exactly ``key``; never a ``ref``), never in Java or other sources
  (:func:`mask_file_text`, :func:`mask_diff`, :func:`mask_section`).

A placeholder value (``${…}``, ``#{…}``, ``@…@``, empty; ``sbmig.kb.redact._PLACEHOLDER_RE``) is not a secret.
Text without anything to mask comes back as the same string. Every scan is linear (each character is examined a
bounded number of times) and charged to a work budget per input; on any failure inside (the budget included) the
input is withheld as a whole (:data:`WITHHELD`): sending a secret on because the masker failed is the worse
outcome. Nothing here raises. The fix loop rejects an attempt that writes :data:`MASK_TOKEN` into a project file
(``BuildFixLoop._mask_token_rejected``), so a masked value never reaches the project.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import PurePosixPath

from sbmig.kb.redact import _PARAM_RE, _PLACEHOLDER_RE, get_redactor, key_words

log = logging.getLogger("sbmig.fix.prompt_mask")

# 가린 값 자리에 넣는 토큰. 실제 파일에는 나올 수 없는 형태다
MASK_TOKEN = "__SBMIG_MASKED_SECRET__"
# 검사를 끝내지 못한 입력 대신 보내는 문장
WITHHELD = f"{MASK_TOKEN} (sbmig withheld this text: it could not be checked for secrets)"
# 마스킹 토큰이 프로젝트 파일에 들어간 시도를 되돌릴 때 다음 요청에 보내는 문장
MASK_TOKEN_SENTENCE = (f"the change wrote the mask token {MASK_TOKEN} into {{files}}: sbmig hides secret values in the "
                       "prompt with that token; a masked value is left as it is in the file, change other lines only")

# 마지막 단어로는 비밀로 보이지 않지만 값이 비밀인 키. 단어 단위로 비교해서 sonar.login, SONAR_LOGIN이 모두 맞는다
SECRET_KEY_NAMES = frozenset({("sonar", "login")})
SETTINGS_SUFFIXES = frozenset({".properties", ".yml", ".yaml"})
XML_SUFFIXES = frozenset({".xml"})
_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")
_TOKEN_STOP = frozenset(" \t\r\n\f\v\"'<>`")
_AUTH_STOP = frozenset(" \t\r\n\f\v/\\?#<>\"'`")
_ORACLE_RE = re.compile(r"jdbc:oracle:[a-z]{1,16}:[^\s\"'<>`/@:]{1,256}/(?P<v>[^\s\"'<>`@]{1,256})@",
                        re.IGNORECASE)
_FENCE_RE = re.compile(r"(`{3,})([\w+-]*)")
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.:")
_KEY_ATTRS = frozenset({"name", "key", "property"})
_VALUE_TAGS = frozenset({"value", "param-value"})
_NAME_TAGS = frozenset({"param-name", "name", "key"})
# 글이 key=value 줄일 수 있는 요소. Spring의 <value>와 <props>다
_LINES_TAGS = frozenset({"value", "props"})
# 이름 안 어디에 있어도 비밀번호를 뜻하는 단어. 글자 값을 가진 속성에만 쓴다
_SECRET_WORDS_ANYWHERE = frozenset({"password", "passwd", "pwd", "secret", "credential", "credentials",
                                    "passphrase"})
# 이름이 이 단어들을 품거나 정확히 key인 속성의 글자 값을 가리는 요소
_PROPERTY_TAGS = frozenset({"property", "constructor-arg", "entry"})
_PC_PREFIXES = frozenset({"p", "c"})
_KV_KEY_MAX = 64
_LANG_KIND = {"xml": "xml", "yaml": "yaml", "yml": "yaml", "properties": "properties"}
_SCHEME_MAX = 32
_AUTH_MAX = 4096
_KEY_MAX = 256
_TAG_NAME_MAX = 128
_PLACEHOLDER_MAX = 4096


class _OverBudget(Exception):
    pass


class _Budget:
    """입력 하나에 허용하는 작업량. 넘으면 ``_OverBudget``을 던진다."""

    def __init__(self, n: int):
        self.left = 64 * n + 1_000_000
        self.red = get_redactor()
        self.keys: dict[str, bool] = {}          # 이번 입력에서 이미 판단한 키

    def charge(self, k: int) -> None:
        """``k``만큼 작업했다고 센다. 남은 양이 없으면 ``_OverBudget``을 던진다. 그러면 입력 전체를 보내지 않는다."""
        self.left -= max(1, k)
        if self.left < 0:
            raise _OverBudget()


def _is_placeholder(value: str) -> bool:
    """가릴 필요가 없는 값이면 True를 반환한다. 빈 값, 이미 가린 값, ``${db.password}`` 같은 플레이스홀더다."""
    v = value.strip()
    if not v or v == MASK_TOKEN:
        return True
    return len(v) <= _PLACEHOLDER_MAX and bool(_PLACEHOLDER_RE.match(v))


def _secret_key(key: str, b: _Budget) -> bool:
    """설정 키의 이름이 비밀번호나 토큰 같은 비밀 값을 뜻하면 True를 반환한다. True면 호출하는 쪽이 값을 가린다.
    같은 키는 입력 하나에서 한 번만 판단한다."""
    k = key.strip().strip("\"'")
    if not 0 < len(k) <= _KEY_MAX:
        return False
    hit = b.keys.get(k)
    if hit is None:
        b.charge(len(k))
        hit = b.keys[k] = bool(tuple(key_words(k)) in SECRET_KEY_NAMES or b.red.is_secret_key(k))
    return hit


def _apply(text: str, spans: list[tuple[int, int]]) -> str:
    """구간을 토큰으로 바꾼 텍스트를 반환한다. 구간이 없으면 같은 문자열을 반환한다."""
    if not spans:
        return text
    spans.sort()
    out: list[str] = []
    pos = 0
    for s, e in spans:
        if e <= pos:
            continue
        s = max(s, pos)
        out.append(text[pos:s])
        out.append(MASK_TOKEN)
        pos = e
    out.append(text[pos:])
    return "".join(out)


def _add(spans: list[tuple[int, int]], text: str, s: int, e: int) -> None:
    """비밀 값의 위치 ``[s, e)``를 가릴 구간 목록에 더한다. 모든 검사 함수가 찾은 값을 이 함수로 넘긴다.
    앞뒤 공백은 구간에서 뺀다. 빈 값과 플레이스홀더는 비밀이 아니므로 더하지 않는다."""
    while s < e and text[s].isspace():
        s += 1
    while e > s and text[e - 1].isspace():
        e -= 1
    if e > s and not _is_placeholder(text[s:e]):
        spans.append((s, e))


# ---- URL 사용자 정보와 Oracle thin URL
def _url_spans(text: str, b: _Budget, spans: list[tuple[int, int]]) -> None:
    """URL 사용자 정보(``scheme://user:PASSWORD@host``)의 비밀번호를 가릴 구간으로 더한다.
    사용자 이름과 주소는 그대로 둔다. 파일 종류와 상관없이 모든 텍스트에 적용한다."""
    n = len(text)
    i = 0
    while True:
        j = text.find("://", i)
        if j < 0:
            b.charge(n - i)
            return
        b.charge(j - i + 3)
        k = j
        while k > 0 and j - k < _SCHEME_MAX and text[k - 1] in _SCHEME_CHARS:
            k -= 1
        while k < j and not text[k].isalpha():
            k += 1
        a = j + 3
        e = a
        limit = min(n, a + _AUTH_MAX)
        while e < limit and text[e] not in _AUTH_STOP:
            e += 1
        b.charge(e - a + (j - k))
        if k < j:
            at = text.rfind("@", a, e)
            if at > a:
                colon = text.find(":", a, at)
                if colon >= 0:
                    _add(spans, text, colon + 1, at)
        i = max(e, j + 3)


def _oracle_spans(text: str, b: _Budget, spans: list[tuple[int, int]]) -> None:
    """Oracle thin URL(``jdbc:oracle:thin:user/PASSWORD@host``)의 비밀번호를 가릴 구간으로 더한다."""
    # 반복 횟수에 상한이 있는 정규식이라 시작 위치마다 수백 문자까지만 본다
    last = 0
    for m in _ORACLE_RE.finditer(text):
        b.charge(m.end() - last)
        last = m.end()
        _add(spans, text, m.start("v"), m.end("v"))
    b.charge(len(text) - last)


def _param_spans(text: str, b: _Budget, spans: list[tuple[int, int]]) -> None:
    """URL 토큰 안에서 ``?``, ``&``, ``;`` 뒤에 오는 비밀 이름 매개변수의 값을 구간으로 더한다.
    URL 토큰은 ``://``가 들어 있고 공백, 따옴표, ``<``, ``>``로 끝나는 문자열이다."""
    n = len(text)
    i = 0
    while True:
        j = text.find("://", i)
        if j < 0:
            b.charge(n - i)
            return
        s = j
        while s > i and text[s - 1] not in _TOKEN_STOP:
            s -= 1
        e = j + 3
        while e < n and text[e] not in _TOKEN_STOP:
            e += 1
        b.charge(e - i)
        if any(c in text[j:e] for c in "?&;"):
            for m in _PARAM_RE.finditer(text, s, e):
                b.charge(m.end() - m.start())
                if _secret_key(m.group("k"), b):
                    _add(spans, text, m.start("v"), m.end("v"))
        i = e


def _text_spans(text: str, b: _Budget) -> list[tuple[int, int]]:
    """파일 종류를 몰라도 찾을 수 있는 비밀 값, 즉 URL 안의 비밀번호 구간을 모두 모은다."""
    spans: list[tuple[int, int]] = []
    _url_spans(text, b, spans)
    _oracle_spans(text, b, spans)
    _param_spans(text, b, spans)
    return spans


# ---- 설정 파일(.properties, .yml, .yaml)
def _settings_spans(text: str, b: _Budget, spans: list[tuple[int, int]], yaml: bool) -> None:
    """줄마다 ``key = value`` / ``key: value``를 보고 비밀 키의 값을 구간으로 더한다.
    yaml 블록 값(``|``, ``>``)과 properties의 줄 이어 쓰기(``\\``)도 값으로 본다."""
    n = len(text)
    pos = 0
    block_indent = -1          # yaml 블록 값의 키 들여쓰기. 이보다 깊은 줄은 값이다
    cont = False               # properties 줄 이어 쓰기 중이다
    while pos <= n:
        nl = text.find("\n", pos)
        end = n if nl < 0 else nl
        b.charge(end - pos + 1)
        line_end = end - 1 if end > pos and text[end - 1] == "\r" else end
        ls = pos
        while ls < line_end and text[ls] in " \t":
            ls += 1
        indent = ls - pos
        if cont:
            cont = _odd_backslashes(text, ls, line_end)
            _add(spans, text, ls, line_end - 1 if cont else line_end)
        elif block_indent >= 0 and (ls == line_end or indent > block_indent):
            _add(spans, text, ls, line_end)
        else:
            block_indent = -1
            state = _settings_line(text, ls, line_end, spans, yaml, b)
            if state == "block":
                block_indent = indent
            elif state == "cont":
                cont = True
        if nl < 0:
            return
        pos = nl + 1


def _odd_backslashes(text: str, s: int, e: int) -> bool:
    """줄 끝의 백슬래시가 홀수 개면 True를 반환한다. properties에서 값이 다음 줄로 이어진다는 표시다.
    짝수 개면 백슬래시 문자 자체를 쓴 것이라 이어지지 않는다."""
    k = 0
    while e - k - 1 >= s and text[e - k - 1] == "\\":
        k += 1
    return k % 2 == 1


def _settings_line(text: str, s: int, e: int, spans: list[tuple[int, int]], yaml: bool, b: _Budget) -> str:
    """설정 파일 한 줄을 본다. 비밀 키의 값이면 구간을 더한다.
    다음 줄부터 yaml 블록 값이면 ``block``, properties 값이 다음 줄로 이어지면 ``cont``, 그 밖에는 빈 문자열을 반환한다."""
    if s >= e or text[s] in "#!":
        return ""
    if text.startswith("- ", s):                      # yaml 목록 표시
        s += 2
        while s < e and text[s] in " \t":
            s += 1
    sep = -1
    k = s
    while k < e and k - s <= _KEY_MAX:
        c = text[k]
        if c == "=" or (c == ":" and (k + 1 >= e or text[k + 1] in " \t" or not yaml)):
            sep = k
            break
        k += 1
    if sep <= s or not _secret_key(text[s:sep], b):
        return ""
    v = sep + 1
    while v < e and text[v] in " \t":
        v += 1
    if v >= e:
        return ""
    if yaml and text[v:e].rstrip() in ("|", ">", "|-", ">-", "|+", ">+"):
        return "block"
    if text[v] in "\"'":
        close = text.find(text[v], v + 1, e)
        if close > v:
            _add(spans, text, v + 1, close)
            return ""
    stop = e
    if yaml:                                        # yaml 줄 끝 주석은 값이 아니다
        hash_at = text.find(" #", v, e)
        if hash_at >= 0:
            stop = hash_at
    elif _odd_backslashes(text, v, stop):
        _add(spans, text, v, stop - 1)
        return "cont"
    _add(spans, text, v, stop)
    return ""


# ---- XML
def _xml_spans(text: str, b: _Budget, spans: list[tuple[int, int]]) -> None:
    """XML의 비밀 값을 구간으로 더한다.
    ``<password>x</password>``, ``<property name="password" value="x"/>``, ``password="x"`` 속성,
    ``<property name="password"><value>x</value>``, ``<param-name>password</param-name><param-value>x``를 본다.
    ``<prop key="password">x</prop>``의 글과 ``<value>``, ``<props>`` 글 안의 ``password=x`` 줄도 본다."""
    n = len(text)
    i = 0
    pending = False                                 # 다음 <value> / <param-value>의 내용이 비밀 값이다
    while True:
        lt = text.find("<", i)
        if lt < 0:
            b.charge(n - i)
            return
        b.charge(lt - i + 1)
        j = lt + 1
        if j >= n or text[j] in "/!?":
            i = j
            continue
        while j < n and j - lt <= _TAG_NAME_MAX and text[j] in _NAME_CHARS:
            j += 1
        name = text[lt + 1:j]
        if not name:
            i = lt + 1
            continue
        k = j
        q = ""
        while k < n:
            c = text[k]
            if q:
                if c == q:
                    q = ""
                elif c == "<":
                    break
            elif c in "\"'":
                q = c
            elif c in "<>":
                break
            k += 1
        b.charge(k - j)
        if k >= n or text[k] != ">":
            i = max(k, lt + 1)                      # 닫히지 않은 태그다. 다음 '<'부터 다시 본다
            continue
        local = name.rsplit(":", 1)[-1]
        self_closing = text[k - 1] == "/"
        if pending and local not in _VALUE_TAGS:
            pending = False
        key_attr, value_span = _xml_attrs(text, j, k - 1 if self_closing else k, b, spans)
        own_secret = False                          # <prop key="password">x</prop>: 이 요소의 글이 비밀 값이다
        if key_attr is not None and (_secret_key(key_attr, b) or (
                local in _PROPERTY_TAGS and (key_attr.strip() == "key" or _word_secret(key_attr, b)))):
            if value_span is not None:
                _add(spans, text, value_span[0], value_span[1])
            elif not self_closing:
                pending = True
                own_secret = True
        i = k + 1
        if self_closing:
            continue
        close = text.find("<", k + 1)
        b.charge((close if close >= 0 else n) - k)
        if close < 0:
            continue
        secret_elem = _secret_key(local, b) or (pending and local in _VALUE_TAGS) or own_secret
        if not secret_elem and text.startswith("</", close):
            _kv_parts(text, k + 1, close, b, spans)
        if not secret_elem and local in _LINES_TAGS:
            # <value>와 <props>의 글은 key=value 줄일 수 있다. 줄마다 비밀 키의 값을 가린다
            if text.startswith("</", close):
                _settings_in(text, k + 1, close, b, spans)
            elif text.startswith("<![CDATA[", close) and not text[k + 1:close].strip():
                cd = text.find("]]>", close + 9)
                b.charge((cd if cd >= 0 else n) - close)
                if cd >= 0:
                    _settings_in(text, close + 9, cd, b, spans)
        if secret_elem:
            if text.startswith("</", close):
                _add(spans, text, k + 1, close)
            elif text.startswith("<![CDATA[", close) and not text[k + 1:close].strip():
                cd = text.find("]]>", close + 9)
                b.charge((cd if cd >= 0 else n) - close)
                if cd >= 0:
                    _add(spans, text, close + 9, cd)
            if local in _VALUE_TAGS:
                pending = False
        elif local in _NAME_TAGS and text.startswith("</", close) and _secret_key(text[k + 1:close], b):
            pending = True


def _settings_in(text: str, s: int, e: int, b: _Budget, spans: list[tuple[int, int]]) -> None:
    """XML 요소 안에 properties 형식으로 쓴 설정(``text[s:e]``)에서 비밀 키의 값을 가릴 구간으로 더한다.
    Spring XML의 ``<value>``와 ``<props>`` 안에 이런 줄이 있다."""
    sub: list[tuple[int, int]] = []
    _settings_spans(text[s:e], b, sub, False)
    spans.extend((a + s, z + s) for a, z in sub)


def _xml_attrs(text: str, s: int, e: int, b: _Budget,
               spans: list[tuple[int, int]]) -> tuple[str | None, tuple[int, int] | None]:
    """시작 태그의 속성을 읽는다. (name/key/property 속성 값, value 속성 값 구간)을 반환한다.
    이름이 비밀 키인 속성(``password="x"``)의 값은 바로 구간으로 더한다."""
    key_attr: str | None = None
    value_span: tuple[int, int] | None = None
    p = s
    b.charge(e - s)
    while p < e:
        while p < e and text[p].isspace():
            p += 1
        a = p
        while p < e and not text[p].isspace() and text[p] not in "=/>":
            p += 1
        attr = text[a:p]
        while p < e and text[p].isspace():
            p += 1
        if not attr:
            p += 1
            continue
        if p >= e or text[p] != "=":
            continue
        p += 1
        while p < e and text[p].isspace():
            p += 1
        if p < e and text[p] in "\"'":
            q = text[p]
            close = text.find(q, p + 1, e)
            if close < 0:
                return key_attr, value_span
            vs, ve = p + 1, close
            p = close + 1
        else:
            vs = p
            while p < e and not text[p].isspace():
                p += 1
            ve = p
        _kv_parts(text, vs, ve, b, spans)
        raw_local = attr.rsplit(":", 1)[-1]
        local = raw_local.lower()
        if ":" in attr and attr.split(":", 1)[0] in _PC_PREFIXES and not local.endswith("-ref") \
                and (local == "key" or _word_secret(raw_local, b)):
            # p:clientSecretValue="x", p:key="x": 이름 안에 비밀 단어가 있는 속성의 글자 값이다
            _add(spans, text, vs, ve)
        if local in _KEY_ATTRS:
            key_attr = text[vs:ve] if ve - vs <= _KEY_MAX else ""
        elif local == "value":
            value_span = (vs, ve)
        elif _secret_key(attr, b):
            _add(spans, text, vs, ve)
    return key_attr, value_span


def _word_secret(key: str, b: _Budget) -> bool:
    """키의 단어 가운데 하나라도 비밀번호를 뜻하는 단어면 True를 반환한다. token, key만 든 이름은 아니다."""
    if not 0 < len(key) <= _KEY_MAX:
        return False
    b.charge(len(key))
    return any(w in _SECRET_WORDS_ANYWHERE for w in key_words(key))


def _kv_parts(text: str, s: int, e: int, b: _Budget, spans: list[tuple[int, int]]) -> None:
    """``;``로 나뉜 ``Key=Value`` 조각에서 키가 비밀이면 값을 구간으로 더한다. 연결 문자열의 ``Password=x;``다."""
    if text.find("=", s, e) < 0:
        return
    b.charge(e - s)
    pos = s
    while pos < e:
        semi = text.find(";", pos, e)
        end = e if semi < 0 else semi
        eq = text.find("=", pos, end)
        if eq > pos:
            key = text[pos:eq].strip()
            if key and "\n" not in key and len(key) <= _KV_KEY_MAX and _secret_key(key, b):
                vend = text.find("\n", eq, end)
                _add(spans, text, eq + 1, end if vend < 0 else vend)
        pos = end + 1


# ---- 공개 함수
def file_kind(path: str | None) -> str:
    """확장자로 파일 종류(``properties``, ``yaml``, ``xml``)를 정한다. 종류에 따라 비밀 키를 찾는 방법이 다르다.
    Java 소스 같은 그 밖의 파일이면 빈 문자열이다. 그때는 키 이름은 보지 않고 URL 안의 비밀번호만 가린다."""
    suffix = PurePosixPath(str(path or "").strip()).suffix.lower()
    if suffix == ".properties":
        return "properties"
    if suffix in SETTINGS_SUFFIXES:
        return "yaml"
    if suffix in XML_SUFFIXES:
        return "xml"
    return ""


def _guarded(fn: Callable[[str, _Budget], str], text: str, what: str) -> str:
    """마스킹 함수 ``fn``을 작업량 상한을 두고 실행한다. 공개 마스킹 함수는 모두 이 함수를 거친다.
    중간에 실패하면 텍스트 대신 ``WITHHELD``를 반환한다. 비밀 값이 그대로 나가는 것보다 내용이 빠지는 편이 낫다."""
    try:
        return fn(text, _Budget(len(text)))
    except Exception as e:  # noqa: BLE001 - 검사를 끝내지 못한 텍스트는 보내지 않는다
        log.warning("prompt masking failed on %s (%d chars, %s): the text is withheld", what, len(text),
                    type(e).__name__)
        return WITHHELD


def _mask_kind(text: str, kind: str, b: _Budget) -> str:
    """파일 종류(``file_kind``)에 맞는 방법으로 비밀 값을 찾아 토큰으로 바꾼다. URL 안의 비밀번호는 항상 가린다."""
    spans = _text_spans(text, b)
    if kind in ("properties", "yaml"):
        _settings_spans(text, b, spans, kind == "yaml")
    elif kind == "xml":
        _xml_spans(text, b, spans)
    return _apply(text, spans)


def mask_text(text: str) -> str:
    """텍스트 안의 URL 비밀번호, URL 매개변수의 비밀번호, Oracle thin URL 비밀번호를 토큰으로 가린다.
    가릴 것이 없으면 받은 문자열을 그대로 반환한다. 검사를 끝내지 못하면 텍스트 전체 대신 ``WITHHELD``를 반환한다."""
    if not text or ("://" not in text and "racle:" not in text.lower()):
        return text
    return _guarded(lambda t, b: _apply(t, _text_spans(t, b)), text, "a prompt message")


def mask_file_text(path: str | None, text: str) -> str:
    """파일 내용(전체나 일부 줄)의 비밀 값을 토큰으로 가린다.
    설정 파일과 XML이면 비밀 키의 값도 가린다. 그 밖의 파일은 URL과 Oracle thin URL의 비밀번호만 가린다.
    검사를 끝내지 못하면 내용 대신 ``WITHHELD``를 반환한다."""
    if not text:
        return text
    kind = file_kind(path)
    return _guarded(lambda t, b: _mask_kind(t, kind, b), text, str(path or "a file"))


def _diff_unsafe(text: str, path: str | None, b: _Budget) -> str:
    """``mask_diff``의 본문이다. 실패를 처리하지 않으므로 ``_guarded`` 안에서만 호출한다.
    diff 머리줄에서 파일 종류를 읽고, 내용 줄은 앞의 ``+``, ``-``, 공백 표시를 떼고 그 종류로 검사한다.
    줄마다 따로 검사한다. 여러 줄에 걸친 값은 이어서 보지 않는다."""
    lines = text.split("\n")
    kind = file_kind(path)
    out: list[str] = []
    for ln in lines:
        b.charge(len(ln) + 1)
        if ln.startswith("diff --git "):
            kind = file_kind(ln.rsplit(" b/", 1)[-1] if " b/" in ln else ln.split()[-1])
            out.append(ln)
        elif ln.startswith(("+++ ", "--- ")):
            target = ln[4:].strip()
            if ln.startswith("+++ ") and target != "/dev/null":
                kind = file_kind(target.removeprefix("b/"))
            out.append(ln)
        elif kind and ln[:1] in ("+", "-", " ") and not ln.startswith("@@"):
            body = ln[1:]
            spans: list[tuple[int, int]] = []
            if kind in ("properties", "yaml"):
                _settings_spans(body, b, spans, kind == "yaml")
            else:
                _xml_spans(body, b, spans)
            out.append(ln[:1] + _apply(body, spans))
        else:
            out.append(ln)
    return _apply(joined := "\n".join(out), _text_spans(joined, b))


def mask_diff(text: str, path: str | None = None) -> str:
    """diff의 비밀 값을 토큰으로 가린다. 바뀐 줄은 그 파일의 종류로 판단한다.
    파일 이름은 ``diff --git`` / ``+++`` 줄에서 읽는다. 그런 줄이 없으면 ``path``의 종류를 쓴다.
    검사를 끝내지 못하면 diff 대신 ``WITHHELD``를 반환한다."""
    if not text:
        return text
    return _guarded(lambda t, b: _diff_unsafe(t, path, b), text, "a diff")


def _section_unsafe(text: str, b: _Budget) -> str:
    """``mask_section``의 본문이다. 실패를 처리하지 않으므로 ``_guarded`` 안에서만 호출한다.
    프롬프트를 위에서부터 읽으며 코드 펜스 앞의 경로 줄을 기억해 두고, 펜스 안의 내용을 그 파일 종류로 가린다.
    닫히지 않은 펜스는 펜스로 보지 않는다. 그 뒤의 글은 URL 안의 비밀번호만 가린다."""
    lines = text.split("\n")
    out: list[str] = []
    cur: str | None = None
    i = 0
    while i < len(lines):
        ln = lines[i]
        b.charge(len(ln) + 1)
        m = _FENCE_RE.fullmatch(ln)
        if m is None:
            if ln.startswith("// "):
                rest = ln[3:]
                cur = rest.split(": ", 1)[1].strip() if rest.startswith("reference copy") and ": " in rest \
                    else (rest.split(maxsplit=1) or [""])[0].rstrip(":")
            elif ln.startswith("What it changed in ") and ln.endswith(":"):
                cur = ln[len("What it changed in "):-1].strip()
            out.append(ln)
            i += 1
            continue
        fence, lang = m.group(1), m.group(2).lower()
        end = i + 1
        while end < len(lines) and lines[end] != fence:
            end += 1
        b.charge(end - i)
        if end >= len(lines):                       # 닫히지 않은 펜스다. 나머지는 펜스 밖으로 본다
            out.append(ln)
            i += 1
            continue
        body = "\n".join(lines[i + 1:end])
        if lang == "diff":
            masked = _diff_unsafe(body, cur, b)
        else:
            kind = file_kind(cur) or _LANG_KIND.get(lang, "")
            masked = _mask_kind(body, kind, b) if kind else body
        out.append(ln)
        out.append(masked)
        out.append(fence)
        i = end + 1
    joined = "\n".join(out)
    return _apply(joined, _text_spans(joined, b))


def mask_section(text: str) -> str:
    """수정 스크립트 프롬프트의 절 하나를 마스킹한다.
    코드 펜스 안은 바로 위 ``// <경로>`` 줄이나 펜스 언어로 파일 종류를 정해서 가린다. diff 펜스는 diff로 가린다.
    펜스 밖에서는 URL과 Oracle thin URL의 비밀번호만 가린다. 검사를 끝내지 못하면 절 대신 ``WITHHELD``를 반환한다."""
    if not text:
        return text
    return _guarded(_section_unsafe, text, "a prompt section")


def contains_token(data: bytes) -> bool:
    """파일 내용에 마스킹 토큰이 들어 있는지 확인한다."""
    return MASK_TOKEN.encode("ascii") in data


def count_tokens(data: bytes) -> int:
    """파일 내용에 마스킹 토큰이 몇 번 나오는지 센다.
    수정 루프가 시도 전후의 개수를 비교한다. 늘었으면 LLM이 가린 값을 파일에 쓴 것이라 그 시도를 되돌린다."""
    return data.count(MASK_TOKEN.encode("ascii"))


__all__ = [
    "MASK_TOKEN",
    "MASK_TOKEN_SENTENCE",
    "WITHHELD",
    "contains_token",
    "file_kind",
    "mask_diff",
    "mask_file_text",
    "mask_section",
    "mask_text",
]
