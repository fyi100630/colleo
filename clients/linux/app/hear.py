"""Speech to text on this computer, for the team's walkie-talkie and meetings.

Runs in the brain's Python, which has the speech model's runtime:
`hear.py MODEL [LANGUAGE]`. One JSON line in, {"id", "pcm"} with base64 PCM16
24 kHz mono; one out, {"id", "text"}. Nothing is stored or sent anywhere.
"""

import base64
import json
import sys

from colleo.audio import local_speech

RATE = 24000


def main():
    out, sys.stdout = sys.stdout, sys.stderr  # a library's own words are no answers
    model = local_speech.Model(sys.argv[1])
    language = sys.argv[2] if len(sys.argv) > 2 else ""
    for line in sys.stdin:
        m = json.loads(line)
        text = model.transcribe(base64.b64decode(m["pcm"]), RATE, language)
        print(json.dumps({"id": m["id"], "text": text}), file=out, flush=True)


if __name__ == "__main__":
    main()
