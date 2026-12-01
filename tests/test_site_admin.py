# -*- coding: utf-8 -*-

import json
import threading
import urllib.error
import urllib.request

from site_admin.server import (
    AdminError,
    SiteAdmin,
    AdminServer,
    project_public,
    validate_content,
)


def _sample(**overrides):
    notice = {
        "id": "n-demo",
        "title": "示例平台",
        "note": "新用户可领。",
        "href": "https://example.com/claim",
        "date": "2026-11-15",
        "published": True,
    }
    notice.update(overrides)
    return {
        "download": {
            "mode": "manual",
            "version": "1.3.9",
            "windowsUrl": "https://example.com/XingYaoCode-1.3.9.exe",
            "fileName": "XingYaoCode-1.3.9.exe",
        },
        "notices": [notice],
    }


def test_claim_guide_is_optional_and_must_be_https():
    without = validate_content(_sample())
    assert without["notices"][0]["guide"] == ""
    with_guide = validate_content(_sample(guide="https://example.com/how"))
    assert with_guide["notices"][0]["guide"] == "https://example.com/how"
    try:
        validate_content(_sample(guide="http://example.com/how"))
    except AdminError as exc:
        assert "领取流程" in str(exc)
    else:
        raise AssertionError("http 领取流程不应通过")


def test_manual_download_rejects_plain_http():
    payload = _sample()
    payload["download"]["windowsUrl"] = "http://example.com/XingYaoCode-1.3.9.exe"
    try:
        validate_content(payload)
    except AdminError as exc:
        assert "https://" in str(exc)
    else:
        raise AssertionError("http 下载地址不应通过")


def test_unpublished_notice_is_left_out_of_the_public_file():
    data = validate_content(_sample(published=False))
    public = project_public(data)
    assert public["notices"] == []
    assert public["works"] == []
    assert public["download"]["version"] == "1.3.9"


def _sample_work(**overrides):
    work = {
        "id": "w-xingyuan",
        "name": "星渊",
        "subtitle": "极简暗黑 Windows 桌面整理工具",
        "summary": "桌面收纳与 3D 黑洞回收站",
        "tag": "Windows 10/11",
        "version": "1.0.2",
        "downloadMode": "gitee",
        "downloadUrl": "https://gitee.com/feng-chenhao/xingyuan/releases/download/v1.0.2/XingYuan.exe",
        "repoUrl": "https://gitee.com/feng-chenhao/xingyuan",
        "icon": "assets/xingyuan-icon.png",
        "published": True,
    }
    work.update(overrides)
    return work


def test_works_omitted_defaults_to_empty_and_validates_fields():
    without_works = validate_content(_sample())
    assert without_works["works"] == []

    payload = _sample()
    payload["works"] = [
        _sample_work(
            highlights=["3D 黑洞回收站", "  "],
            images=[{"src": "assets/works/xingyuan-desktop.webp", "caption": "桌面截图"}],
        ),
        _sample_work(id="w-hidden", name="内部工具", icon="https://example.com/icon.png", published=False),
    ]
    validated = validate_content(payload)
    assert len(validated["works"]) == 2
    assert validated["works"][0]["icon"] == "assets/xingyuan-icon.png"
    assert validated["works"][0]["highlights"] == ["3D 黑洞回收站"]
    assert validated["works"][0]["images"] == [
        {"src": "assets/works/xingyuan-desktop.webp", "caption": "桌面截图"}
    ]
    assert validated["works"][1]["highlights"] == []
    assert validated["works"][1]["images"] == []

    public = project_public(validated)
    assert [w["id"] for w in public["works"]] == ["w-xingyuan"]
    assert public["works"][0]["images"][0]["src"] == "assets/works/xingyuan-desktop.webp"


def test_works_rejects_unsafe_urls_and_icon_paths():
    for bad_icon in ("../secret.json", "/assets/xingyuan-icon.png", "javascript:alert(1)", "http://example.com/a.png"):
        payload = _sample()
        payload["works"] = [_sample_work(icon=bad_icon)]
        try:
            validate_content(payload)
        except AdminError as exc:
            assert "软件图标" in str(exc)
        else:
            raise AssertionError(f"不安全图标路径不应通过: {bad_icon}")

    for bad_img in ("", "../secret.json", "http://example.com/a.png", "javascript:alert(1)"):
        payload = _sample()
        payload["works"] = [_sample_work(images=[{"src": bad_img, "caption": "test"}])]
        try:
            validate_content(payload)
        except AdminError as exc:
            assert "详情图片" in str(exc)
        else:
            raise AssertionError(f"不安全截图路径不应通过: {bad_img}")

    payload = _sample()
    payload["works"] = [_sample_work(downloadUrl="http://example.com/setup.exe")]
    try:
        validate_content(payload)
    except AdminError as exc:
        assert "https://" in str(exc)
    else:
        raise AssertionError("http 软件下载地址不应通过")

    payload = _sample()
    payload["works"] = [_sample_work(repoUrl="http://gitee.com/feng-chenhao/xingyuan")]
    try:
        validate_content(payload)
    except AdminError as exc:
        assert "https://" in str(exc)
    else:
        raise AssertionError("http 项目链接不应通过")


def test_login_required_to_change_content(tmp_path):
    website = tmp_path / "website"
    state = tmp_path / "state"
    website.mkdir()
    (website / "index.html").write_text("<html>星瑶Code</html>", encoding="utf-8")
    admin = SiteAdmin(website, state, password="secret-pass")
    server = AdminServer(("127.0.0.1", 0), admin)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        status, _, body = _request(port, "PUT", "/api/content", _sample())
        assert status == 401
        assert "登录" in body["error"]

        status, headers, _ = _request(
            port, "POST", "/api/login", {"username": "mou", "password": "wrong"}
        )
        assert status == 401

        status, headers, _ = _request(
            port, "POST", "/api/login", {"username": "mou", "password": "secret-pass"}
        )
        assert status == 200
        set_cookie = next(
            value for key, value in headers.items() if key.lower() == "set-cookie"
        )
        cookie = set_cookie.split(";", 1)[0]

        hidden = _sample(published=False, title="已下架")
        visible = _sample()
        visible["notices"].append(hidden["notices"][0])
        visible["notices"][1]["id"] = "n-hidden"
        visible["works"] = [
            _sample_work(),
            _sample_work(id="w-hidden", name="未上架软件", published=False),
        ]
        status, _, saved = _request(port, "PUT", "/api/content", visible, cookie=cookie)
        assert status == 200
        assert [item["id"] for item in saved["notices"]] == ["n-demo", "n-hidden"]
        assert [item["id"] for item in saved["works"]] == ["w-xingyuan", "w-hidden"]

        public = json.loads((website / "data" / "site.json").read_text(encoding="utf-8"))
        assert [item["id"] for item in public["notices"]] == ["n-demo"]
        assert [item["id"] for item in public["works"]] == ["w-xingyuan"]

        assert admin.resolve_static("/../site_admin/secret.json") is None
        assert admin.resolve_static("/index.html").name == "index.html"
        status, _, home = _request(port, "GET", "/")
        assert status == 200
        assert "星瑶Code" in home

        status, _, changed = _request(
            port,
            "POST",
            "/api/password",
            {"currentPassword": "secret-pass", "newPassword": "new-pass-9"},
            cookie=cookie,
        )
        assert status == 200
        assert changed["ok"] is True
        status, _, _ = _request(
            port, "POST", "/api/login", {"username": "mou", "password": "secret-pass"}
        )
        assert status == 401
        status, _, _ = _request(
            port, "POST", "/api/login", {"username": "mou", "password": "new-pass-9"}
        )
        assert status == 200
    finally:
        server.shutdown()
        server.server_close()


def _request(port, method, path, body=None, cookie=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Origin": f"http://127.0.0.1:{port}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            raw = res.read()
            parsed = _parse(raw, res.headers.get("Content-Type", ""))
            return res.status, dict(res.headers), parsed
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        parsed = _parse(raw, exc.headers.get("Content-Type", ""))
        return exc.code, dict(exc.headers), parsed


def _parse(raw: bytes, content_type: str):
    text = raw.decode("utf-8")
    if "json" in content_type:
        return json.loads(text or "{}")
    return text
