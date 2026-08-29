"""Assemble the 11 annotated slide frames into a Ken-Burns slideshow video.

Each slide becomes its own clip: a slow, constant zoom-in (classic Ken Burns)
so nothing sits as a dead static frame, at a duration long enough to comfortably
fit its matched narration line with room to spare for the viewer to read the
on-screen text too. Clips are then concatenated in order.

Durations here are the source of truth — VIDEO-SCRIPT.md's timestamps are
generated FROM these, not the other way around, so script and video can never
drift out of sync.
"""

import json
import subprocess
from pathlib import Path

FFMPEG = (
    "C:/Users/anujs/AppData/Local/Microsoft/WinGet/Packages/"
    "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/"
    "ffmpeg-9.0.1-full_build/bin/ffmpeg.exe"
)

FRAMES = Path("assets/video-frames")
LIVE = Path("assets/video-frames-live")
OUT = Path("assets")
FPS = 30
W, H = 1600, 900
ZOOM_TARGET = 1.07  # end-of-clip zoom; subtle, not a swoop

# The user's actual recorded narration — durations below were derived from
# whisper.cpp transcript timestamps run against this file, not estimated.
NARRATION_SOURCE = Path("C:/Users/anujs/Downloads/Video Project 1.mp4")
# Real speech ends here (confirmed by both whisper's last segment and
# silencedetect); the source file pads ~35s of silence past this, which the
# final mux trims rather than syncing to.
NARRATION_END = 163.839

# (slide file, seconds, narration — kept here so the two can never disagree)
# Durations are the actual audio-derived timings, not estimates: extracted by
# transcribing the user's real narration (whisper.cpp via ffmpeg's whisper
# filter) and reading back where each line's audio genuinely starts. This is
# why the sequence no longer sums to a round number.
SLIDES = [
    ("slide-01.png", 11.479, "Most agents in this hackathon just have an LLM "
        "pick a stock and buy a call. Pin Desk's different \u2014 it "
        "figures out where dealers are pinning the market, and trades "
        "that instead."),
    ("slide-02.png", 15.400, "Over four trading sessions before judging, "
        "direction is basically a coin flip. Most entrants are building "
        "an LLM that picks a stock and guesses. Pin Desk trades a regime "
        "instead \u2014 one that's actually there in the data."),
    ("slide-03.png", 13.014, "Market makers are short the options retail "
        "traders are long. So to stay hedged, they buy weakness and sell "
        "strength \u2014 and that pins price near the strikes with the "
        "heaviest open interest. That's really the whole thesis."),
    ("slide-04.png", 14.799, "This chart's real, by the way \u2014 SPY's "
        "actual option chain from the live account. Green bars damp "
        "price, red bars amplify it, and the flip point is where they "
        "cross. Right there, at 780 \u2014 that's today's pin."),
    ("slide-05.png", 14.000, "There's five stages here, and the model only "
        "gets one of them. Deterministic code builds the map and "
        "proposes the trade. The LLM can only abstain, or shrink it "
        "down. Then twelve risk gates get the final say."),
    ("slide-06.png", 13.947, "Here's that clamp actually working, on a real "
        "trade. The deterministic system sized two contracts. The model "
        "came back with sixty percent conviction, and cut it down to "
        "one. It can never go the other way \u2014 only smaller."),
    ("slide-07.png", 12.933, "Twelve gates, any one can veto. Two exist "
        "because the desk caught its own mistakes live \u2014 once "
        "trying to double a position it already held, once calling a "
        "knife-edge regime \u2018decided\u2019 when it wasn't."),
    ("slide-08.png", 13.447, "Every cycle checks itself against Alpaca's "
        "official CLI first \u2014 a separate process, a separate login "
        "\u2014 before it trusts its own numbers. Trading API handles "
        "orders, Market Data API pulls the chain."),
    ("slide-09.png", 12.697, "And this isn't simulated. Pin Desk placed a "
        "real four-leg order on Alpaca, got filled better than its "
        "limit, verified it two independent ways, and closed it back to "
        "flat \u2014 with zero human intervention."),
    ("live:terminal.png", 9.696, "That verification, live \u2014 the desk's "
        "own run, then Alpaca's official CLI independently confirming "
        "the account, the equity, and zero open positions."),
    ("live:live-01-gamma.png", 2.987, "This is the dashboard, running live "
        "right now."),
    ("live:live-02-decision.png", 5.973, "Two approved, one stood down, and "
        "we're using about twenty-five percent of the risk cap."),
    ("live:live-03-blotter.png", 5.974, "Twelve cycles, thirteen proposals, "
        "two vetoed \u2014 that's the full history, not just a summary."),
    ("live:live-04-about.png", 4.986, "Even this explanation is pulled from "
        "the same code that actually runs the desk."),
    ("slide-11.png", 12.507, "The competition account's funded, verified, "
        "and untouched. Trading goes live Monday. Pin Desk doesn't guess "
        "\u2014 it reads the market's own hedging pressure, and knows "
        "exactly when to just sit still."),
]


def make_clip(src: Path, seconds: float, out: Path) -> None:
    nframes = max(1, round(seconds * FPS))
    increment = (ZOOM_TARGET - 1.0) / nframes
    vf = (
        f"scale={W*5}:{H*5}:flags=lanczos,"
        f"zoompan=z='min(zoom+{increment:.8f},{ZOOM_TARGET})':"
        f"d={nframes}:s={W}x{H}:fps={FPS}:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    )
    subprocess.run(
        [FFMPEG, "-y", "-loop", "1", "-i", str(src), "-vf", vf,
         "-frames:v", str(nframes), "-pix_fmt", "yuv420p", str(out)],
        check=True, capture_output=True, text=True,
    )


def main() -> None:
    clip_dir = OUT / "video-clips"
    clip_dir.mkdir(exist_ok=True)
    concat_list = clip_dir / "concat.txt"
    lines = []

    for i, (fname, seconds, _) in enumerate(SLIDES, start=1):
        src = (LIVE / fname[5:]) if fname.startswith("live:") else (FRAMES / fname)
        clip = clip_dir / f"clip-{i:02d}.mp4"
        print(f"[{i:2}/{len(SLIDES)}] {fname}  {seconds}s  ->  {clip.name}")
        make_clip(src, seconds, clip)
        lines.append(f"file '{clip.resolve().as_posix()}'")

    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

    silent = OUT / "Pin-Desk-Demo-silent-v2.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
         "-c", "copy", str(silent)],
        check=True, capture_output=True, text=True,
    )
    print(f"\nwritten: {silent}")

    # Mux the user's actual narration onto the newly-retimed video. Trimmed
    # to NARRATION_END, not the source's full length — the source pads
    # ~35s of silence past where the real speech ends, and syncing to that
    # would just reproduce the original drift.
    final = OUT / "Pin-Desk-Demo-synced.mp4"
    subprocess.run(
        [FFMPEG, "-y",
         "-i", str(silent),
         "-i", str(NARRATION_SOURCE),
         "-t", f"{NARRATION_END:.3f}",
         "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         str(final)],
        check=True, capture_output=True, text=True,
    )
    print(f"written: {final}  (video + your real narration, synced)")

    # Emit the timestamped script alongside the video it actually matches.
    t = 0.0
    script_lines = ["# Pin Desk — demo narration, timed to Pin-Desk-Demo-synced.mp4", ""]
    script_lines.append(
        "Generated directly from the video's own per-slide durations — "
        "these timestamps and the rendered video cannot drift apart."
    )
    script_lines.append("")
    for i, (fname, seconds, text) in enumerate(SLIDES, start=1):
        mm0, ss0 = divmod(int(t), 60)
        mm1, ss1 = divmod(int(t + seconds), 60)
        script_lines.append(f"## {mm0}:{ss0:02d}\u2013{mm1}:{ss1:02d}  (slide {i}, {seconds}s)")
        script_lines.append("")
        script_lines.append(f"> {text}")
        script_lines.append("")
        t += seconds
    total_mm, total_ss = divmod(int(t), 60)
    script_lines.append(f"**Total runtime: {total_mm}:{total_ss:02d}**")

    Path("VIDEO-SCRIPT.md").write_text("\n".join(script_lines), encoding="utf-8")
    print("written: VIDEO-SCRIPT.md (timestamps match the video exactly)")


if __name__ == "__main__":
    main()
