#!/usr/bin/env bash
# Downloads the three AI models Umbra uses (about 60 MB in total).
set -e
cd "$(dirname "$0")/../models"

echo "1/3  Pose model (MediaPipe Pose Landmarker lite)"
curl -fL -o pose_landmarker_lite.task \
  https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task

echo "2/3  Sound model (YAMNet)"
curl -fL -o yamnet.tflite \
  https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite

echo "3/3  Hindi speech model for distress words (Vosk small Hindi)"
curl -fL -o vosk-hi.zip https://alphacephei.com/vosk/models/vosk-model-small-hi-0.22.zip
unzip -q -o vosk-hi.zip && rm vosk-hi.zip

echo "Done. Models are in $(pwd)"
