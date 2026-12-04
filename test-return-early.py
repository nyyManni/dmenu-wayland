#!/usr/bin/env python3
"""Run: python3 test-return-early.py path/to/dmenu-wl (needs sway and wtype)."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import tempfile
import time


def wait_for(condition, log):
    deadline = time.monotonic() + 5
    while not condition():
        if time.monotonic() >= deadline:
            raise AssertionError(log.read_text(errors="replace"))
        time.sleep(0.01)


@contextmanager
def menu(binary, candidates, trace, env, *flags):
    with trace.open("wb") as log, sp.Popen(
        [binary, *flags], stdin=sp.PIPE, stdout=sp.PIPE, stderr=log,
        env=dict(env, WAYLAND_DEBUG="client"),
    ) as process:
        try:
            process.stdin.write(candidates)
            process.stdin.close()
            still_open(process, trace, 1)
            yield process
        finally:
            process.kill()


def still_open(process, trace, draws):
    wait_for(lambda: trace.read_bytes().count(b".damage(") >= draws, trace)
    assert process.poll() is None, trace.read_text()


def expect(process, status, stdout):
    assert process.wait(timeout=5) == status
    assert process.stdout.read() == stdout


def check(binary, runtime, env):
    trace = runtime / "menu.log"

    def keys(*args):
        sp.run(["wtype", "-s", "150", *args], env=env, check=True, timeout=5)

    alpha_beta = b"alpha\nbeta\n"
    for candidates in (b"", b"alpha\n", alpha_beta):
        with menu(binary, candidates, trace, env, "-r") as process:
            keys("-k", "Left", "-k", "BackSpace")
            still_open(process, trace, 3)
            keys("-k", "Escape")
            expect(process, 1, b"")

    with menu(binary, b"alpha\nalgae\nbeta\n", trace, env, "-r") as process:
        keys("alz")  # First two edits leave multiple matches; the third leaves none.
        still_open(process, trace, 4)
        keys("-k", "BackSpace", "p")
        expect(process, 0, b"alpha")

    with menu(binary, b"alpha\n", trace, env, "--return-early") as process:
        keys("z")
        still_open(process, trace, 2)
        keys("-k", "BackSpace")
        expect(process, 0, b"alpha")

    with menu(binary, b"\n", trace, env, "-r") as process:
        keys("-k", "Tab")  # Copies the empty selection without changing the query.
        still_open(process, trace, 2)
        keys("-k", "Escape")
        expect(process, 1, b"")

    with menu(binary, alpha_beta, trace, env, "-r") as process:
        keys("-k", "Tab")
        expect(process, 0, b"alpha")

    with menu(binary, alpha_beta, trace, env, "-r") as process:
        keys("-k", "Right", "-k", "Return")
        expect(process, 0, b"beta")

    with menu(binary, alpha_beta, trace, env) as process:
        keys("l")  # Unique with -r disabled: keep the menu open for explicit acceptance.
        still_open(process, trace, 2)
        keys("-M", "shift", "-k", "Return", "-m", "shift")
        expect(process, 0, b"l")

    # Sway's default repeat delay is 600 ms. Holding l narrows alpha/hello to hello.
    candidates = b"alpha\nhello\nbeta\n"
    with menu(binary, candidates, trace, env, "-r") as process:
        keys("-P", "l", "-s", "1000", "-p", "l")
        expect(process, 0, b"hello")
        assert trace.read_bytes().count(b".key(") == 1, trace.read_text()

    # Keep a virtual keyboard connected so the seat retains keyboard capability.
    with menu(binary, alpha_beta, trace, env, "-r") as process, sp.Popen(
        ["wtype", "-s", "60000"], env=env,
    ) as keyboard:
        try:
            wait_for(lambda: re.search(rb"wl_keyboard#\d+\.enter\(", trace.read_bytes()), trace)
            process.send_signal(signal.SIGSTOP)
            try:
                _, status = os.waitpid(process.pid, os.WUNTRACED)
                assert os.WIFSTOPPED(status)
                # Escape must fail the test if l did not auto-accept.
                keys("-k", "l", "-k", "Escape", "-k", "Return")
            finally:
                process.send_signal(signal.SIGCONT)
            expect(process, 0, b"alpha")
            assert len(re.findall(rb"wl_keyboard#\d+\.key\(", trace.read_bytes())) == 6
        finally:
            keyboard.terminate()


def main(binary):
    with tempfile.TemporaryDirectory(prefix="dmenu-return-early-") as temp:
        runtime = Path(temp)
        config = runtime / "sway.conf"
        config.write_text("xwayland disable\noutput * bg #000000 solid_color\n")
        log = runtime / "sway.log"
        env = dict(os.environ, XDG_RUNTIME_DIR=temp, WLR_BACKENDS="headless",
                   WLR_HEADLESS_OUTPUTS="1", WLR_RENDERER="pixman", WLR_LIBINPUT_NO_DEVICES="1")
        for name in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "SWAYSOCK"):
            env.pop(name, None)
        with log.open("wb") as stderr, sp.Popen(
            [os.environ.get("SWAY", "sway"), "-c", str(config)],
            stdout=stderr, stderr=stderr, env=env,
        ) as compositor:
            try:
                wait_for(lambda: any(path.is_socket() for path in runtime.glob("wayland-*")), log)
                env["WAYLAND_DISPLAY"] = next(path.name for path in runtime.glob("wayland-*")
                                              if path.is_socket())
                check(binary, runtime, env)
            finally:
                compositor.terminate()
    print("return-early: headless keyboard regression passed")


if __name__ == "__main__":
    main(sys.argv[1])
