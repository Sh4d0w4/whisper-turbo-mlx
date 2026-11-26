
import sys, json, wave
import numpy as np
from silero_vad import load_silero_vad, get_speech_timestamps

wav = sys.argv[1]
with wave.open(wav, "rb") as w:
    sr = w.getframerate(); n = w.getnframes(); ch = w.getnchannels()
    data = w.readframes(n)
audio = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
if ch > 1:
    audio = audio.reshape(-1, ch)[:, 0]
model = load_silero_vad()
ts = get_speech_timestamps(audio, model, sampling_rate=sr,
                           threshold=0.35, min_speech_duration_ms=150,
                           min_silence_duration_ms=600, speech_pad_ms=200,
                           return_seconds=False)
print(json.dumps({"sr": sr, "duration": len(audio)/sr,
                  "segments": [[t["start"]/sr, t["end"]/sr] for t in ts]}))
