"""로그, 메모, 보고서에 저장소 URL을 쓸 때 사용자 정보(아이디와 비밀번호)를 빼는 모듈.

Used by `sbmig.build.repo_versions` and `sbmig.analyze.jar_coords` for every URL they log or put into a note,
a trace, an error or a source. Only the user info is cut, by its text: no parse and no re-build, so a URL
without user info comes back byte for byte (host case, query, fragment and port untouched). A secret in a
query is NOT masked (credentials belong in the settings file's `<server>`). The request itself keeps the URL
as configured. docs/INTERFACES.md "v2.1z-de".
"""
from __future__ import annotations

import re

# `//` 뒤에서 다음 `/`, `?`, `#` 앞까지의 마지막 `@`까지가 사용자 정보다. 비밀번호에 `@`가 있어도 다 뺀다
_USERINFO_RE = re.compile(r"(?<=//)[^/?#\s]*@")


def without_userinfo(text: str) -> str:
    """문장 안의 모든 URL에서 사용자 정보(``user:password@``)만 빼고 나머지는 그대로 반환한다.
    사용자 정보가 없으면 받은 문자열을 그대로 반환한다."""
    s = text if isinstance(text, str) else str(text)
    if "@" not in s:
        return s
    out, n = _USERINFO_RE.subn("", s)
    return out if n else s


def shown_url(url: str) -> str:
    """로그와 메모에 쓸 URL을 반환한다. 사용자 정보만 빼고 나머지는 한 글자도 바꾸지 않는다."""
    return without_userinfo(url)


def mask_url_secrets(url: str, text: str) -> str:
    """``url``에 들어 있던 사용자 정보와 비밀번호를 ``text``에서 가려 반환한다. 오류 문구에 쓴다.
    Python의 HTTP 모듈은 사용자 정보가 든 URL을 읽지 못하고 그 일부를 오류 문구에 그대로 넣는다.
    ``url``에 사용자 정보가 없으면 ``text``를 그대로 반환한다.

    `http.client.InvalidURL: nonnumeric port: 'pw@host'` carries the password without a scheme, so
    `without_userinfo` alone does not catch it. The user info is read by the same text rule; a password
    shorter than 3 characters is not searched for."""
    out = without_userinfo(str(text or ""))
    m = _USERINFO_RE.search(str(url))
    if not m:
        return out
    userinfo = m.group(0)[:-1]
    password = userinfo.split(":", 1)[1] if ":" in userinfo else ""
    for secret in (userinfo, password):
        if len(secret) >= 3:
            out = out.replace(secret, "***")
    return out
