# The word data file (`…-final.words.json`)

UTF-8 JSON that tells a program, or an AI video tool, when each word is said in the exported
audio. All times are seconds from the start of that audio. The SRT, audio and JSON of one export
come from the same version of the project.

Check `format` is `audio-to-srt-project` and `format_version` is `1`. New fields may be added
without a new version; a field that changes its meaning gets one.

| Field | Meaning |
|---|---|
| `export` | `id`, `made` (UTC), `revision` of the project, and the `files` made with it |
| `original_file` | Name of the file that was imported |
| `duration` | Length of the edited timeline. A compressed file can end slightly later |
| `settings` | Language chosen for recognition, speech model, how Hindi is written, caption size |
| `words` | Every word that is left, in the order it is spoken |
| `captions` | `number`, `start`, `end`, `lines` as in the SRT, and the ids of its `words` |
| `audio_parts` | What the audio is made of, in order, without gaps |
| `deleted_parts` | Parts of the original that are gone, also where a new recording replaced them |

## A word

| Field | Meaning |
|---|---|
| `id` | Stays the same for this word in later exports, unless the file is transcribed or matched again |
| `text` | As shown in the captions, in the chosen letters |
| `stored_text` | The word before Hindi was changed to other letters for display |
| `recognised_text` | What the speech model heard. `null` for a word you typed yourself or that came from your script |
| `start`, `end` | `null` when only the time of the sentence is known; then use its caption |
| `timing` | `word`: from the speech model. `manual`: set by you. `uncertain`: may be wrong. `estimate`: a guess. `missing`: none |
| `confidence` | 0 to 1 from the speech model, or `null`. It is too optimistic for Hindi |
| `language` | Language the phrase was recognised in. A Hindi phrase can contain English words |
| `caption` | Number of its caption. `null` when the SRT holds English captions |
| `corrected` | Any of `text`, `time`, `added` |
| `from_script` | The word came from your own script |
| `needs_check` | The app still marks this word as worth checking |
| `partly_cut` | A cut went through this word |
| `new_recording` | Id of the re-recorded line it belongs to, or `null` |

## An audio part

`start` and `end` are times in the exported audio. `from` is `original` or `new_recording`, and
`source_start` and `source_end` are the times in that recording. `recording` is the id of the new
recording, or `null`.

## English captions

When the SRT was exported in English, `captions` holds the English lines with an empty `words`
list, and `words` still holds what was really said. Match them by time.

## Example

```json
{
  "format": "audio-to-srt-project", "format_version": 1, "duration": 60.275,
  "words": [{"id": 12, "text": "stock", "stored_text": "stock", "recognised_text": "stork",
             "start": 1.24, "end": 1.58, "timing": "word", "confidence": 0.62, "language": "hi",
             "caption": 1, "corrected": ["text"], "from_script": false, "needs_check": false,
             "partly_cut": false, "new_recording": null}],
  "captions": [{"number": 1, "start": 0.4, "end": 1.9, "lines": ["आज हम stock"], "words": [10, 11, 12]}],
  "audio_parts": [{"start": 0.0, "end": 60.275, "from": "original", "recording": null,
                   "source_start": 0.0, "source_end": 60.275}],
  "deleted_parts": []
}
```
