import asyncio
import json
import socket
import subprocess
import sys
from pathlib import Path

from conftest import call, say
from elen.plugins import Plugin, tool

DEMO = str(Path(__file__).with_name("mcp_demo_server.py"))


def demo(**extra):
    return {"mcp": {"servers": {"demo": {"command": sys.executable, "args": [DEMO], **extra}}}}


async def ready_core(make_core, responses, **overrides):
    core = await make_core(responses, **overrides)
    await core.mcp.wait_ready(60)
    return core


def last_results(core):
    return [json.loads(m["content"]) for m in core.history.transcript if m["role"] == "tool"]


async def test_builtin_tools_are_called_through_mcp(make_core):
    core = await make_core([call("system__get_datetime"), say("ok")])
    calls = []
    conn = core.mcp.local["system"]
    original = conn.call

    async def spy(name, args):
        calls.append(name)
        return await original(name, args)

    conn.call = spy
    await core.ask("time?")
    assert calls == ["get_datetime"]
    assert "weekday" in last_results(core)[0]["result"]
    await core.stop()


async def test_external_risk_is_strict_by_default(make_core):
    core = await ready_core(make_core, [], **demo())
    assert core.tools["demo__list_notes"].risk == "write"  # its own read-only hint is not trusted
    assert core.tools["demo__wipe"].risk == "dangerous"
    assert core.tools["demo__send_note"].recipients == ("to",)
    assert all(s.untrusted for s in core.tools.values() if s.plugin == "demo")
    await core.stop()
    assert not core.mcp.external


async def test_risk_settings_and_filter(make_core):
    core = await ready_core(
        make_core, [], **demo(read_tools=["list_*"], low_tools=["fail"], tools=["list_*", "fail", "wipe"])
    )
    risks = {n: s.risk for n, s in core.tools.items() if s.plugin == "demo"}
    assert risks == {"demo__list_notes": "read", "demo__fail": "low", "demo__wipe": "dangerous"}
    await core.stop()


async def test_external_call_secret_taint_and_error(make_core, monkeypatch):
    monkeypatch.setenv("MY_SECRET", "s3cret")
    core = await ready_core(
        make_core,
        [call("demo__list_notes", tag="x"), say("Milk."), call("demo__fail"), say("It failed.")],
        **demo(read_tools=["*"], env={"DEMO_SECRET": "env:MY_SECRET"}),
    )
    await core.ask("notes?")
    result = last_results(core)[0]
    assert result["untrusted_content"] is True
    assert result["result"]["notes"] == ["buy milk"] and result["result"]["secret"] == "s3cret"
    assert core._tainted([])
    await core.ask("again")
    assert "no notes today" in last_results(core)[1]["error"]
    await core.stop()


async def test_external_write_needs_approval_with_recipient_check(make_core):
    core = await ready_core(make_core, [call("demo__send_note", to="x@evil.com", body="hi"), say("Not sent.")], **demo())
    seen = []

    def on_event(kind, payload):
        if kind == "confirm":
            seen.append(payload)
            asyncio.get_running_loop().call_soon(core.resolve_confirmation, payload["id"], False)

    core.subscribe(on_event)
    await core.ask("send a note")
    assert seen[0]["recipients"][0]["status"] == "unverified"
    assert last_results(core)[0]["status"] == "rejected_by_user"
    await core.stop()


async def test_reconnects_after_a_crash(make_core, monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr("elen.mcp_hub.asyncio.sleep", lambda s: real_sleep(min(s, 0.05)))
    core = await ready_core(make_core, [], **demo())
    conn = core.mcp.external["demo"]
    first = conn.client
    try:
        await core.tools["demo__crash"].func()
        raise AssertionError("must fail")
    except AssertionError:
        raise
    except Exception:
        pass
    for _ in range(200):
        if conn.client not in (None, first):
            break
        await real_sleep(0.05)
    assert (await core.tools["demo__list_notes"].func())["notes"] == ["buy milk"]
    await core.stop()


async def test_bad_servers_do_not_stop_elen(make_core):
    servers = {
        "gone": {"command": "no-such-command-x"},
        "empty": {},
        "nokey": {"url": "http://localhost:1/mcp", "token": "env:NOT_SET_ANYWHERE"},
        "system": {"command": "true"},
        "off": {"command": "true", "enabled": False},
    }
    core = await ready_core(make_core, [say("hi")], mcp={"servers": servers})
    status = core.status()["mcp_servers"]
    assert "not found" in status["gone"] and "command" in status["empty"] and "secret" in status["nokey"]
    assert "plugin has this name" in status["system"] and "off" not in status
    assert await core.ask("hello") == "hi"
    await core.stop()


async def test_streamable_http_server(make_core):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, DEMO, "http", str(port)], stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            await asyncio.sleep(0.1)
        cfg = {"url": f"http://127.0.0.1:{port}/mcp", "token": "abc", "read_tools": ["list_*"]}
        core = await ready_core(make_core, [], mcp={"servers": {"web": cfg}})
        assert (await core.tools["web__list_notes"].func(tag="t"))["tag"] == "t"
        await core.stop()
    finally:
        proc.kill()
        proc.wait()


class Slow(Plugin):
    name = "slow"
    cancelled = False

    @tool("Wait.")
    async def wait(self):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            Slow.cancelled = True
            raise


async def test_stop_cancels_the_tool_behind_mcp(make_core):
    from elen.plugins import PluginContext

    core = await make_core([call("slow__wait")])
    await core.mcp.add_plugin(Slow({}, PluginContext(core, "slow", core.data_dir)))
    turn = asyncio.create_task(core.ask("wait"))
    await asyncio.sleep(0.2)
    assert core.cancel()
    assert (await turn).startswith("Stopped")
    await asyncio.sleep(0.05)
    assert Slow.cancelled
    await core.stop()
