# Audio to SRT

Turns an English, Hindi or Hinglish recording into a timed `.srt` caption file.
It runs on your own computer (Windows, Mac or Linux). Your recordings are never uploaded.

## Start it

1. Install **[Python 3.13.17](https://www.python.org/downloads/release/python-31317/)**. The newest
   Python, 3.15, does not work with this app yet. Versions 3.10 to 3.14 do.
   On Windows, tick **Add python.exe to PATH** during installation.
2. Download this project and unzip it.
3. Open the folder and start the app:
   - **Windows:** double-click `start-windows.bat`
   - **Mac:** double-click `start-mac-linux.command` and close the warning. Then open
     **System Settings > Privacy & Security** and press **Open Anyway**. Needed only once
   - **Linux:** run `python3 start.py`
4. Your browser opens the app. Keep the black window open while you use it.

The first start needs the internet to install its parts. FFmpeg is included.

## Use it

1. Choose or drop an audio or video file, then press **Transcribe**. The first time, this
   downloads the speech model shown on the button.
2. Open **Fix words or use my script**. Correct the text, or paste your script the way you
   actually said it, then press **Match to audio**. The app finds the time of every word again.
   This is the best way to get accurate Hinglish captions.
3. Press **Next word to check** to hear the doubtful words.
4. Click any word to play from there. The waveform, the clock and the highlighted word always
   show the same moment. Drag the waveform to move, use **+** and **-** to zoom, and press
   Space to play or pause.
5. Click a word to correct it. The panel under its caption changes the word, its time, or the
   caption: split, join, or move a word up or down. Every change is saved at once and can be
   undone, also after you close the app. Corrected words get a blue bar.
6. To remove audio, press **Select audio**, then drag over the waveform or click the first and
   last word. **Delete selection**, **Trim before** and **Trim after** ask first and let you
   hear the result. The gap closes and later captions move along. Your original stays
   untouched, and **Listen to: Original** plays it with the removed parts in red.
7. To say one line again, click a word in it and press **Re-record this caption**, or select any
   part of the audio and press **Re-record selection**. Press **Record**, speak, press **Stop**.
   **Play the take** plays your recording, and **Hear it in place** plays it with the speech around
   it. Correct the text if needed, then choose **Keep this take** or **Try again**. Nothing changes
   until you keep a take. Later words and captions move to fit, the new words are marked for
   checking, and Undo brings the old line back. **Sound and language** has the part to use, the
   blend at the joins, volume matching and the spoken language.
8. Choose how Hindi is written, then press **Export audio and captions**. It makes an M4A, an MP3
   if you want one, the SRT and a file with the time of every word. In Chrome and Edge, **Save all
   to a folder** lets you choose the place. **Download SRT** gives only the captions.

**Exports:** all files come from one version of the project, and the audio is made again from your
original file in full quality. The app then reads the finished files back and checks that sound
and captions match, also after cuts and re-recorded lines. Some video editors shift M4A or MP3
sound by a few hundredths of a second, so look at the first and last caption there too. If you
edit after exporting, export again. The time file is described in [docs/word-data.md](docs/word-data.md).

**Microphone:** the browser asks for permission the first time. The app listens only between
**Record** and **Stop**, and recordings stay on this computer. Use the same microphone, in the same
place and room, as the first recording: matching the volume cannot hide a different sound.

**My words:** a list of names, places, brands and spellings. It guides the speech model, and the
app suggests changes where it may have misheard one. It never changes a word by itself.

**English captions:** set **Captions** to **English**, then either

- press **Translate with Gemini**, which needs a free key from
  [aistudio.google.com/apikey](https://aistudio.google.com/apikey), or
- press **Copy a message for ChatGPT**, and paste the reply back.

Both keep the original times. Only caption text is sent, never audio. On Gemini's free plan,
Google may use that text to improve its products, and people may read it.

## Speech models

| Model | Download | Memory advised | Use it for |
|---|---|---|---|
| Hinglish specialist | 3.7 GB | 7 GB | Hinglish. The default. About 2 to 3 minutes per minute of audio without a graphics card |
| Accurate (`large-v3-turbo`) | 1.7 GB | 7 GB | English, or when speed matters. About 1 minute per minute |
| Largest (`large-v3`) | 3.2 GB | 12 GB | Difficult recordings, with an NVIDIA card |
| Light (`small`) | 0.6 GB | Any | Older computers. Weak for Hindi |

After the download, transcription works offline. An NVIDIA card also needs NVIDIA's CUDA 12
libraries (cuBLAS and cuDNN 9); without them the app says so and uses the processor.

## What to expect

- Speech models make many mistakes on fast Hinglish. On our test reel, about 1 in 3 Hinglish
  words were wrong before matching a script, and the marks catch only some of them.
- Your script has to be in the words and language you spoke. An English script for Hinglish
  speech is refused; use the English captions option for that.
- If you said something that is not in your script, the app tells you where.
- **Roman letters** uses a word list first; other words are spelled by sound and get a dotted
  underline. Add your own spellings in `captioner/words.py`.

## Credits

The Hinglish specialist uses [Duolect](https://huggingface.co/Hamzakhan27/duolect-hinglish-turbo-ct2)
by Hamzakhan27, licensed CC BY-SA 4.0. The others are OpenAI Whisper models, run with
[faster-whisper](https://github.com/SYSTRAN/faster-whisper). The waveform is drawn by
[wavesurfer.js](https://wavesurfer.xyz), BSD 3-Clause, which is included in the app.

## Where files are kept

Imported files, transcripts and every take you record, also rejected ones, are in `data/`, and models are in `models/`. **Delete** in the app
removes the app's copy, never your original.

## For developers

```
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
python -m captioner
```

To add another transcription engine, implement `captioner/engines/base.py`.
