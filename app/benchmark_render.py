"""Repeat exports on one fixed source range without writing to the library."""
import argparse
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from config import QUALITY_PROFILES
from edit import render_vertical
from subs import make_ass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--end", type=float, required=True)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--framing", choices=("auto", "fit", "speaker"), default="auto")
    args = parser.parse_args()
    if not args.source.is_file() or not 0 <= args.start < args.end or not 1 <= args.repeat <= 10:
        parser.error("Provide an existing source, a valid range and 1–10 repetitions.")

    with tempfile.TemporaryDirectory(prefix="viralclip-benchmark-") as directory:
        work = Path(directory)
        make_ass([], args.start, args.end, work / "captions.ass")
        observations = []
        for profile in QUALITY_PROFILES:
            times = []
            for _ in range(args.repeat):
                output = work / f"{profile}.mp4"
                started = time.perf_counter()
                render_vertical(args.source, args.start, args.end, "captions.ass", output,
                                work, quality=profile, framing=args.framing)
                times.append(round(time.perf_counter() - started, 3))
            properties = json.loads(subprocess.check_output(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "stream=width,height,avg_frame_rate:format=duration,size",
                 "-of", "json", str(output)], text=True,
            ))
            observations.append({"profile": profile, "seconds": times,
                                 "median_seconds": statistics.median(times), **properties})
    print(json.dumps({"framing": args.framing, "results": observations}, indent=2))


if __name__ == "__main__":
    main()
