"""Render the real settings in both editions using fully intercepted mock APIs."""
import os
from pathlib import Path

from test_task_spaces_host_browser import browser, page_env  # shared isolated real-HTML fixture


def test_standing_authorization_settings_visible_without_approval_toggle(page_env):
    page, calls, errors, edition = page_env
    for width, height in ((1024, 768), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("document.getElementById('settingsBtn').click()")
        page.locator("#setPanel").wait_for(state="visible")
        row = page.get_by_text("操作权限：常设授权", exact=True)
        row.scroll_into_view_if_needed()
        assert row.is_visible()
        assert page.locator('[data-tg="highRiskConfirm"]').count() == 0
        assert page.locator("#setBody").get_by_text("所有模型及子代理免操作审批；保留日志、备份及环境硬限制。", exact=True).count() == 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        folder = os.environ.get("STANDING_AUTH_SCREENSHOTS")
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(folder) / f"{edition}-{width}.png"))
    assert not errors
    assert not any(path in ("/api/relay/prompt", "/api/prompt", "/api/approve") for path, _ in calls)
