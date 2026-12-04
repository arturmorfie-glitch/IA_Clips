"""Opt-in audio/visual speaker heuristic for the reduced tracking proxy.

This does not identify people. It only prefers a tracked face when its mouth
motion aligns with waveform changes more strongly than competing faces.
"""
from collections import deque

import cv2
import numpy as np


def mouth_motion(previous, current):
    change = cv2.absdiff(previous, current).astype(np.float32)
    # Subtract motion also present above the mouth (camera and head movement).
    return max(0.0, float(change[24:35, 8:26].mean() - change[8:20, 8:26].mean()))


def correlation(samples):
    if len(samples) < 12:
        return 0.0
    audio, motion = np.asarray(samples, dtype=float).T
    if audio.std() < 0.005 or motion.std() < 0.2:
        return 0.0
    return float(np.corrcoef(audio, motion)[0, 1])


class ActiveSpeaker:
    def __init__(self, audio, sample_rate, seconds_per_frame):
        self.audio = audio
        self.samples_per_frame = sample_rate * seconds_per_frame
        self.detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        self.reset()

    def reset(self):
        self.previous = {}
        self.evidence = {}

    def face_patch(self, gray, box):
        x1, y1, x2, y2 = box.astype(int)
        height, width = gray.shape
        left, right = max(0, x1), min(width, x2)
        top = max(0, y1)
        bottom = min(height, y1 + int((y2 - y1) * 0.6))
        roi = gray[top:bottom, left:right]
        if min(roi.shape, default=0) < 24:
            return None
        faces = self.detector.detectMultiScale(roi, scaleFactor=1.15, minNeighbors=4, minSize=(24, 24))
        if not len(faces):
            return None
        x, y, w, h = max(faces, key=lambda rect: rect[2] * rect[3])
        return cv2.resize(roi[y:y+h, x:x+w], (36, 36), interpolation=cv2.INTER_AREA)

    def pick(self, image, boxes, ids, frame):
        start = int(frame * self.samples_per_frame)
        stop = int((frame + 1) * self.samples_per_frame)
        audio = self.audio[start:stop]
        if not audio.size or ids is None or self.detector.empty():
            return None
        loudness = float(np.sqrt(np.dot(audio, audio) / audio.size))
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        previous, self.previous = self.previous, {}
        tracks = []
        for index, (box, track) in enumerate(zip(boxes, ids)):
            patch = self.face_patch(gray, box)
            if patch is None:
                continue
            self.previous[track] = patch
            if track in previous:
                history = self.evidence.setdefault(track, deque(maxlen=24))
                history.append((loudness, mouth_motion(previous[track], patch)))
                tracks.append((correlation(history), index))
        self.evidence = {track: history for track, history in self.evidence.items()
                         if track in self.previous}
        tracks.sort(reverse=True)
        if not tracks or loudness < 0.015:
            return None
        best, index = tracks[0]
        next_best = tracks[1][0] if len(tracks) > 1 else 0.0
        return index if best >= 0.4 and best - next_best >= 0.15 else None
