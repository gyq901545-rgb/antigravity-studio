"""Mode touch guard: full Studio source, mocked APIs, no model calls.
Requires local Playwright Chromium. Does not use the running service or state.
"""
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest
from playwright.sync_api import sync_playwright
from _frontend_helpers import inject_edition_boot_hook, resolve_chrome_executable

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def browser():
    chrome = resolve_chrome_executable(("MODE_GUARD_CHROME", "COMPOSER_CHROME"))
    if not chrome:
        pytest.skip("MODE_GUARD_CHROME / COMPOSER_CHROME not configured")
    with sync_playwright() as pw:
        instance = pw.chromium.launch(executable_path=chrome, args=["--no-sandbox", "--disable-dev-shm-usage"])
        yield instance
        instance.close()


@pytest.fixture(params=[(1024, 768), (768, 1024), (390, 844)], ids=["ipad-landscape", "ipad-portrait", "phone"])
def ui(browser, request):
    width, height = request.param
    hook = """  window.__modeTest = {
      state: () => ({mode:CHAT_MODE, council:NEXT_COUNCIL,
        stored:localStorage.getItem('agy_chat_mode'), model:sel.value,
        effort:$('effortSel').value, text:inp.value}),
      prime: () => {
        session='mode-test';useRelay={provider:'mock',model:'same-high',effort:'high'};
        RELAY.list=[{id:'mock',name:'mock',models:['same-high'],modelMeta:{'same-high':{reasoning_modes:['high']}}}];
        allSessions=[{sessionId:session}];
        sel.innerHTML='<option value="relay:mock:same-high">same-high</option>';
        sel.value='relay:mock:same-high';$('effortSel').value='high';
        inp.value='未发送的草稿';autoGrow();
      },
      send: () => send(),
      setText: text => {inp.value=text;autoGrow();},
      openAgent: () => openModePicker('agent')
    };"""
    html, script_overrides = inject_edition_boot_hook("index.html", hook, replace_boot=True)
    ctx = browser.new_context(viewport={"width": width, "height": height}, has_touch=True, is_mobile=True)
    events, errors = [], []

    def route(r):
        parsed = urlparse(r.request.url)
        if parsed.hostname != "mode-guard.invalid":
            r.abort()
            raise AssertionError("Unexpected external request blocked")
        events.append({"path": parsed.path, "method": r.request.method, "body": r.request.post_data_json if r.request.method == "POST" else None})
        if parsed.path == "/":
            return r.fulfill(body=html, content_type="text/html")
        if parsed.path in script_overrides:
            return r.fulfill(body=script_overrides[parsed.path], content_type="application/javascript")
        if parsed.path.startswith("/static/"):
            p = ROOT / parsed.path.lstrip("/")
            if p.is_file():
                kind = "application/javascript" if p.suffix == ".js" else "text/css" if p.suffix == ".css" else "application/octet-stream"
                return r.fulfill(body=p.read_bytes(), content_type=kind)
            return r.fulfill(status=404)
        if parsed.path == "/api/relay/prompt":
            return r.fulfill(body='data: {"text":"本地模拟回复"}\n\ndata: {"done":true}\n\n', content_type="text/event-stream")
        return r.fulfill(body='{}', content_type="application/json")

    ctx.route("**/*", route)
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto("https://mode-guard.invalid/")
    page.wait_for_function("window.__modeTest && document.getElementById('stComposerDock')")
    page.evaluate("window.__modeTest.prime()")
    yield page, events
    assert not errors, errors
    ctx.close()


def state(page):
    return page.evaluate("window.__modeTest.state()")


def sent(events):
    return [r["body"] for r in events if r["path"] == "/api/relay/prompt"]


def choose(page, mode):
    page.locator(f'input[name="next-chat-mode"][value="{mode}"]').locator("..").tap()


def test_touch_opens_without_changing_or_requesting(ui):
    page, events = ui
    before = state(page)
    count = len(events)
    page.locator("#modeSwitch").tap()
    assert page.locator("#modePicker").evaluate("el => el.open")
    assert state(page) == before
    assert len(events) == count
    assert page.locator("#modePickerCancel").evaluate("el => document.activeElement === el")
    assert page.locator("#modeBar button").count() == 1


@pytest.mark.parametrize("dismiss", ["cancel", "close", "escape", "backdrop"])
def test_draft_changes_discarded_on_dismiss(ui, dismiss):
    page, events = ui
    before = state(page)
    page.locator("#modeSwitch").tap()
    choose(page, "chat")
    page.locator("#modeCouncilDraft").locator("..").tap()
    assert state(page) == before
    if dismiss == "escape":
        page.keyboard.press("Escape")
    elif dismiss == "backdrop":
        page.touchscreen.tap(2, 2)
    else:
        page.locator("#modePickerCancel" if dismiss == "cancel" else "#modePickerClose").tap()
    assert not page.locator("#modePicker").evaluate("el => el.open")
    assert state(page) == before
    page.locator("#modeSwitch").tap()
    assert page.locator('input[value="agent"][name="next-chat-mode"]').is_checked()
    assert not page.locator("#modeCouncilDraft").is_checked()
    assert not sent(events)


def test_apply_changes_mode_but_not_model_effort_or_draft(ui):
    page, events = ui
    before = state(page)
    page.locator("#modeSwitch").tap()
    choose(page, "plan")
    page.locator("#modePickerApply").tap()
    after = state(page)
    assert after["mode"] == after["stored"] == "plan"
    assert not after["council"]
    assert all(after[k] == before[k] for k in ("model", "effort", "text"))
    assert "Plan" in page.locator("#modeSwitch").inner_text()
    assert not sent(events)


def test_background_send_blocked_while_dialog_open(ui):
    page, events = ui
    before = state(page)
    page.locator("#modeSwitch").tap()
    choose(page, "chat")
    page.evaluate("window.__modeTest.send()")
    assert not sent(events)
    assert state(page) == before
    page.locator("#modePickerCancel").tap()


def test_enter_on_accidental_open_cancels_not_applies(ui):
    page, _ = ui
    before = state(page)
    page.locator("#modeSwitch").tap()
    page.keyboard.press("Enter")
    assert not page.locator("#modePicker").evaluate("el => el.open")
    assert state(page) == before


def test_repeat_tap_cannot_switch_or_arm_council(ui):
    page, events = ui
    before = state(page)
    rect = page.locator("#modeSwitch").bounding_box()
    x, y = rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2
    page.touchscreen.tap(x, y)
    page.touchscreen.tap(x, y)
    assert state(page) == before
    assert not sent(events)


def test_touch_geometry_and_no_horizontal_overflow(ui):
    page, _ = ui
    switch = page.locator("#modeSwitch").bounding_box()
    assert switch["height"] >= 44
    page.locator("#modeSwitch").tap()
    viewport = page.viewport_size
    panel = page.locator("#modePicker").bounding_box()
    assert panel["x"] >= 0 and panel["x"] + panel["width"] <= viewport["width"]
    assert panel["y"] >= 0 and panel["y"] + panel["height"] <= viewport["height"]
    choices = page.locator("#modePicker .mode-choice")
    for i in range(choices.count()):
        assert choices.nth(i).bounding_box()["height"] >= 44
    assert page.locator("#modePickerApply").bounding_box()["height"] >= 44
    assert page.locator("#modePickerCancel").bounding_box()["height"] >= 44
    apply = page.locator("#modePickerApply").bounding_box()
    cancel = page.locator("#modePickerCancel").bounding_box()
    assert apply["x"] - cancel["x"] - cancel["width"] >= 10
    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")


def test_council_requires_apply_then_resets_once_without_model_change(ui):
    page, events = ui
    page.locator("#modeSwitch").tap()
    choose(page, "chat")
    page.locator("#modeCouncilDraft").locator("..").tap()
    assert not state(page)["council"]
    page.locator("#modePickerApply").tap()
    assert state(page)["council"] and "下条议会" in page.locator("#modeSwitch").inner_text()
    page.evaluate("window.__modeTest.send()")
    first = sent(events)
    assert len(first) == 1
    assert first[0]["mode"] == "chat" and first[0]["council"] is True
    assert first[0]["model"] == "same-high" and first[0]["effort"] == "high"
    assert not state(page)["council"] and state(page)["mode"] == "chat"
    assert "下条议会" not in page.locator("#modeSwitch").inner_text()
    page.evaluate("window.__modeTest.setText('下一条普通消息');window.__modeTest.send()")
    assert len(sent(events)) == 2
    assert sent(events)[1]["council"] is False
    assert sent(events)[1]["mode"] == "chat"


def test_agent_shortcut_also_requires_apply(ui):
    page, _ = ui
    page.locator("#modeSwitch").tap()
    choose(page, "chat")
    page.locator("#modePickerApply").tap()
    page.evaluate("window.__modeTest.openAgent()")
    assert page.locator("#modePicker").evaluate("el => el.open")
    assert state(page)["mode"] == "chat"
    assert page.locator('input[value="agent"][name="next-chat-mode"]').is_checked()
    page.locator("#modePickerCancel").tap()
    assert state(page)["mode"] == "chat"
