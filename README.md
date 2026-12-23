# Audio to SRT

Turns an English, Hindi or Hinglish recording into a timed `.srt` caption file.
It runs on your own computer (Windows, Mac or Linux). Your recordings are never uploaded.

## Start it

1. Install **Python 3.10 to 3.13** from [python.org](https://www.python.org/downloads/).
   On Windows, tick **Add python.exe to PATH** during installation.
2. Download this project and unzip it.
3. Open the folder and start the app:
   - **Windows:** double-click `start-windows.bat`
   - **Mac:** right-click `start-mac-linux.command`, then choose **Open**
   - **Linux:** run `python3 start.py`
4. Your browser opens the app. Keep the black window open while you use it.

The first start needs the internet to install its parts. FFmpeg is included.

## Use it

1. Choose or drop an audio or video file.
2. Pick the language. Use **Hinglish** when Hindi and English are mixed.
3. Press **Transcribe**. The first time, this downloads the speech model shown on the button.
4. Press **Next word to check** to hear the words the model was unsure about.
5. Choose how Hindi is written, then press **Download SRT**.

Words cannot be corrected inside the app yet. For now, edit the `.srt` in a text editor.

## Speech models

| Model | Download | Memory advised | Use it for |
|---|---|---|---|
| `large-v3-turbo` | 1.6 GB | 7 GB | Most computers |
| `large-v3` | 3.1 GB | 12 GB | Computers with an NVIDIA card, or difficult recordings |
| `small` | 0.5 GB | Any | Older computers. Weak for Hindi |

The app suggests one for your computer. After the download, transcription works offline.

## What to expect

- Speech models make mistakes, more so with Hindi, names and noisy audio. The marks
  catch only some of them, and few of the Hindi ones, so read the captions before publishing.
- In our tests with read-aloud sentences, about 1 in 16 English words and 1 in 3 Hindi words
  differed from the correct text. About half of the Hindi ones were close misspellings.
- **Roman letters** changes only how words are written. Words from the built-in list are used
  first; others are spelled by sound and get a dotted underline. Choose **Original** to see
  exactly what was recognised.
- Add your own spellings in `captioner/words.py`.
- Turning Roman Hindi back into Devanagari works only for common words.

## Where files are kept

Imported files and transcripts are in `data/`, and models are in `models/`. **Delete** in the app
removes the app's copy, never your original.

## For developers

```
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
python -m captioner
```

To add another transcription engine, implement `captioner/engines/base.py`.
