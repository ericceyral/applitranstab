# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the application

```bash
# Activate the virtual environment first
source .venv/bin/activate          # macOS/Linux
.venv\Scripts\activate.bat         # Windows

# Launch
python guitar_tab.py
```

## Environment setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install PyQt5                  # GUI framework — not in requirements.txt yet
```

`requirements.txt` lists the audio stack (librosa, sounddevice, pydub, scipy, numpy). **PyQt5 must also be installed** — it was added after the initial requirements file was created and is not yet listed there.

For MP3/MP4 support, `ffmpeg` must be installed separately (system package, not pip).

## Architecture

The entire application lives in a single file: `guitar_tab.py` (~800 lines).

### Data flow

```
Audio source (file or mic)
    └─► Worker thread (FileWorker / RealtimeWorker)
            └─► _fund_filter() → harmonic range only
            └─► librosa pitch detection → MIDI note number
            └─► pyqtSignal.emit(midi, confidence, timestamp)   ← thread boundary
    └─► MainWindow._note_sig (Qt signal, thread-safe)
            └─► Tablature.add_note()
            └─► MainWindow._refresh_tab() → QTextEdit.setPlainText()

Tablature.columns (list of TabColumn)
    └─► PlaybackWorker
            └─► Karplus-Strong synthesis per note → np.ndarray
            └─► sounddevice.play() on background thread
            └─► progress signal (col index, ~40 ms) ← thread boundary
    └─► MainWindow._on_play_progress()
            └─► Tablature.cursor_col = col_idx
            └─► QTextEdit re-render + ensureCursorVisible()
```

### Key classes

| Class | Role |
|---|---|
| `Tablature` | Data model. Holds `TabColumn` list. `add_note()` maps MIDI → (string, fret) via `_best_pos()`. `to_text()` renders ASCII tab, injects `▼` cursor row when `cursor_col ≥ 0`. |
| `FileWorker(QThread)` | Batch pipeline: pydub load → harmonic separation → fundamental filter → onset detection → pYIN → emits notes. |
| `RealtimeWorker(QThread)` | Streaming pipeline: sounddevice callback → 1.2 s rolling buffer → fundamental filter → YIN → anti-debounce 250 ms → emits notes with timestamp corrected to the centre of the analysis window. |
| `PlaybackWorker(QThread)` | Synthesises each `TabColumn` with Karplus-Strong, plays via sounddevice, emits `progress(int)` with the current column index at ~40 ms intervals. |
| `NoteSignals(QObject)` | Carrier for `pyqtSignal`s used by FileWorker and RealtimeWorker (Qt requires signals on QObject subclasses). |
| `TuningDialog(QDialog)` | Modal dialog for tuning selection. Produces a `result` dict with keys `names_low_to_high`, `display_names`, `display_midi`. |
| `MainWindow(QMainWindow)` | Main window. Owns `Tablature`, manages worker lifecycle, handles all UI actions. |

### Tuning dict convention

All tuning state is passed as a plain dict:
```python
{
    "names_low_to_high": ["E2","A2","D3","G3","B3","E4"],  # input order (low→high)
    "display_names":     ["E4","B3","G3","D3","A2","E2"],  # reversed, for tab display
    "display_midi":      [64, 59, 55, 50, 45, 40],         # reversed, index 0 = string 1 (e)
}
```
`display_midi[0]` is always the highest string (index 0 = `e` in `STR_LABELS`).

### Playhead rendering

`Tablature.cursor_col` (int, default `-1`) drives the `▼` indicator row. When `≥ 0`, `_render()` prepends a cursor row to the affected chunk:

```
 |-----▼--------|      ← cursor row (only present when cursor_col ≥ 0)
e|--3--2--0--1--|
B|--3--1--0--3--|
...
```

The `▼` width and offset match the column's actual character width in the rendered text. `MainWindow._on_play_progress()` updates `cursor_col`, re-renders, and calls `ensureCursorVisible()` to keep the playhead in view. On stop or finish, `cursor_col` is reset to `-1` and the row disappears.

Line number estimate for auto-scroll: `chunk_idx * 7` (6 string rows + 1 blank between chunks). This is approximate — it holds as long as no chunk has a cursor row from a previous render still in the document, which is guaranteed because the full text is replaced on each update.

### Thread safety

Workers must never touch Qt widgets directly. All results cross the thread boundary via `pyqtSignal`. In `MainWindow`, the private `_note_sig = pyqtSignal(int, float, float)` re-emits from the workers so the slot `_on_note` always runs on the GUI thread.

`PlaybackWorker` defines its own `finished`, `error`, and `progress` signals at class level (not via `NoteSignals`) because it has no note-emission role.

### Audio pipeline details

**Sampling constants**

| Constant | Value | Notes |
|---|---|---|
| `SR` | 44 100 Hz | Full CD-quality rate for sharper onset resolution |
| `HOP` | 1 024 samples | ~23 ms/frame — same temporal resolution as 512 @ 22 050 Hz |
| `STFT_N` | 4 096 | FFT size for harmonic separation and onset detection |
| `FMIN_HZ` | ~82 Hz (E2) | Lowest open string |
| `FMAX_HZ` | ~1 319 Hz (E6) | Highest fret (24) on highest string |

**Fundamental filter (`_fund_filter`)**

Butterworth bandpass, 4th order, zero-phase (`sosfiltfilt`), passband `[FMIN_HZ × 0.85 … FMAX_HZ]`. Applied after harmonic separation in both modes. Removes sub-bass and harmonic content above the guitar's fundamental range so pYIN/YIN sees only the note fundamental, reducing octave errors.

**Harmonic separation (`_harmonic_blackman`)**

Replaces `librosa.effects.harmonic` in both workers. Uses a **Blackman-windowed STFT** (`n_fft=STFT_N`, `window='blackman'`) for both the forward and inverse transform. Blackman window sidelobe level: −74 dB vs −43 dB for Hann, which reduces spectral leakage between adjacent harmonics and improves the HPSS mask quality. `librosa.decompose.hpss` operates on the complex spectrogram so phase is preserved through the inverse transform.

**Transcription — file mode (`FileWorker`)**

- Harmonic separation: `_harmonic_blackman(y, margin=4)`.
- Onset detection: `librosa.onset.onset_strength` with `window='blackman'` produces the envelope; `onset_detect` uses it with `backtrack=True` (energy computed from `y_f`). `delta=0.06`, `wait=4 frames`.
- Pitch: `librosa.pyin`, `frame_length=4096`, search range `[FMIN_HZ × 0.95 … FMAX_HZ × 1.05]`.
- Pitch analysis window: 500 ms after each onset. Per-frame confidence threshold `> 0.30`. Final f0 = confidence-weighted average. Note accepted if mean confidence `≥ 0.20`.

**Transcription — realtime mode (`RealtimeWorker`)**

- Harmonic separation: `_harmonic_blackman(total, margin=2)`.
- Uses `librosa.yin`, `frame_length=4096`, same frequency range as file mode.
- 1.2 s rolling buffer, RMS silence gate `< 0.005`.
- Main loop polls every **40 ms** (was 80 ms) for finer timing resolution.
- Same-note debounce: **250 ms** (was 350 ms) — allows notes up to ~240 BPM 16th notes.
- Emitted timestamp: `max(0, elapsed − 0.15 s)` — corrected to the centre of the 300 ms analysis window to reduce the systematic latency bias.

**Tempo preservation**

All timestamps stored in `TabColumn` represent real time offsets within the recording. Playback respects the original tempo via two mechanisms:

1. **Interval fidelity** — notes are placed at `int(ts * SR)` samples apart in the synthesis buffer, preserving every inter-note gap exactly as recorded or detected.
2. **Leading-silence trim** — `PlaybackWorker` computes `adj_ts = timestamp − columns[0].timestamp` so the first note plays immediately at t=0 and the cursor `▼` advances from the start. The rhythm between notes is unchanged.

**Playback (`PlaybackWorker`)**

- Each `TabColumn` is synthesised with the **Karplus-Strong** plucked-string algorithm (decay 0.996).
- Timestamps shifted: `adj_ts[i] = col.timestamp − columns[0].timestamp` (leading silence removed, intervals preserved).
- Note duration = `adj_ts[i+1] − adj_ts[i] + 150 ms`, capped at 1.8 s (minimum 120 ms).
- All notes summed into a single float32 array, peak-normalised to 0.8, played with `sounddevice.play()`.
- `columns` and `display_midi` are copied at construction so mid-playback edits are safe.
- MIDI for synthesis: `display_midi[note.string] + note.fret`.
- `progress(int)` signal fires whenever the active column index changes (~40 ms poll interval); uses `adj_ts` for the comparison so the cursor is synchronised with the audio.

## macOS Tk warning

The system Python 3.9 on macOS ships with Tk 8.5.9 (2009), which does not render widgets. **Do not use tkinter for any UI work in this project.** The GUI was rewritten to PyQt5 specifically because of this. If you add any UI feature, use PyQt5 only.
