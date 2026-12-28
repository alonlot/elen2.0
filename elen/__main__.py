"""Command line entry point.

  elen daemon     run the background service for the GNOME extension
  elen chat       chat in the terminal
  elen ask TEXT   ask one question
  elen status     show models, plugins and tools
  elen config     print the config file path
  elen download-wake-model   get the offline model for the "Hey Ellen" wake word
  elen setup-voice   get the natural local voice (Kokoro), turn it on and say hello
  elen set KEY VALUE   change a setting, for example:
                  elen set brain.base_url http://localhost:11434/v1
                  elen set brain.model qwen2.5:14b
                  elen set plugins.claude_code.model sonnet
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys


def main() -> None:
    argv = sys.argv[1:]
    cmd = argv[0] if argv else "daemon"
    logging.basicConfig(
        level=os.environ.get("ELEN_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if cmd == "daemon":
        from .core import Elen
        from .dbus_service import serve

        async def run() -> None:
            core = Elen()
            await core.start()
            try:
                await serve(core)
            finally:
                await core.stop()

        asyncio.run(run())
    elif cmd == "chat":
        from .cli import run_chat

        run_chat()
    elif cmd == "ask":
        from .cli import run_ask

        run_ask(argv[1:])
    elif cmd == "status":
        from .core import Elen

        async def show() -> None:
            core = Elen(proactive=False)
            await core.start()
            await core.mcp.wait_ready()
            print(json.dumps(core.status(), indent=2))
            await core.stop()

        asyncio.run(show())
    elif cmd == "set" and len(argv) == 3:
        from .config_edit import set_dotted

        path = set_dotted(argv[1], argv[2])
        print(f"Saved to {path}. Restart Elen: systemctl --user restart elen")
    elif cmd == "download-wake-model":
        from .config import data_dir
        from .wake import download_vosk_model

        download_vosk_model(data_dir())
        print("Turn it on: elen set wake.enabled true   then: systemctl --user restart elen")
    elif cmd == "setup-voice":
        from .config import data_dir, load_config
        from .config_edit import set_values
        from .kokoro_voice import download
        from .tts import Speaker

        download(data_dir() / "kokoro")
        set_values("tts", {"enabled": True, "engine": "kokoro"})
        speaker = Speaker(load_config()["tts"])
        if speaker.error:
            sys.exit(f"Speech is off: {speaker.error}")
        asyncio.run(speaker.say("Hello, I am Ellen. This is my new voice."))
        print("Done. Restart Elen: systemctl --user restart elen")
        print("Try another voice: elen set tts.voice bf_emma   Speak every reply: elen set tts.speak_on always")
    elif cmd == "config":
        from .config import ensure_user_config

        print(ensure_user_config())
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
