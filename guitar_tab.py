#!/usr/bin/env python3
"""
GuitarTab Pro - Éditeur de tablatures avec transcription audio temps réel
Dépendances : pip install librosa sounddevice pydub scipy numpy PyQt5
Pour MP3/MP4 : installer ffmpeg (https://ffmpeg.org)
"""

import sys, os, threading, queue, time, warnings
import numpy as np
warnings.filterwarnings("ignore")

# ─── Vérification des dépendances ────────────────────────────────────────────
_REQUIRED = ["librosa", "sounddevice", "pydub", "scipy", "PyQt5"]

def _is_installed(pkg):
    import importlib.util
    return importlib.util.find_spec(pkg) is not None

_MISSING = [p for p in _REQUIRED if not _is_installed(p)]

if _MISSING:
    import subprocess
    print(f"Installation : {', '.join(_MISSING)}")
    subprocess.check_call([sys.executable, "-m", "pip", "install"] + _MISSING)
    print("Redémarrez le programme.")
    sys.exit(0)

import librosa
import sounddevice as sd
from pydub import AudioSegment
from scipy.signal import butter, sosfiltfilt

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QDialog, QWidget,
    QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout,
    QLabel, QLineEdit, QComboBox, QPushButton, QTextEdit,
    QFileDialog, QMessageBox, QProgressDialog,
    QAction, QStatusBar, QFrame, QSizePolicy,
)
from PyQt5.QtCore    import Qt, QThread, pyqtSignal, QObject
from PyQt5.QtGui     import QFont, QColor, QPalette, QTextCursor

# ─── Constantes ───────────────────────────────────────────────────────────────
SR        = 44100
HOP       = 1024
STFT_N    = 4096          # taille FFT pour séparation harmonique et onset detection
FMIN_HZ   = librosa.note_to_hz("E2")
FMAX_HZ   = librosa.note_to_hz("E6")
MAX_FRET  = 24
STR_LABELS = ["e", "B", "G", "D", "A", "E"]

_STD_NAMES = ["E4", "B3", "G3", "D3", "A2", "E2"]
_STD_MIDI  = [64,   59,   55,   50,   45,   40]

_PRESETS = {
    "Standard  (E A D G B e)":          ["E2","A2","D3","G3","B3","E4"],
    "Drop D   (D A D G B e)":            ["D2","A2","D3","G3","B3","E4"],
    "Demi-ton bas (Eb Ab Db Gb Bb Eb)":  ["Eb2","Ab2","Db3","Gb3","Bb3","Eb4"],
    "Ton entier bas (D G C F A D)":      ["D2","G2","C3","F3","A3","D4"],
    "Open G  (D G D G B D)":             ["D2","G2","D3","G3","B3","D4"],
    "Open E  (E B E G# B E)":            ["E2","B2","E3","G#3","B3","E4"],
    "Open D  (D A D F# A D)":            ["D2","A2","D3","F#3","A3","D4"],
    "DADGAD":                            ["D2","A2","D3","G3","A3","D4"],
    "Drop C  (C G C F A D)":             ["C2","G2","C3","F3","A3","D4"],
}

# ─── Filtre fondamental ───────────────────────────────────────────────────────
def _fund_filter(y: np.ndarray, sr: int) -> np.ndarray:
    """Passe-bande Butterworth 4e ordre sur la plage des fondamentaux guitare.
    Élimine le contenu sous-grave et les harmoniques hautes qui biaisent pYIN."""
    lo  = max(20.0, FMIN_HZ * 0.85)
    hi  = min(float(sr) / 2.0 - 1.0, FMAX_HZ)
    if len(y) < 100:
        return y
    sos = butter(4, [lo, hi], btype='bandpass', fs=sr, output='sos')
    return sosfiltfilt(sos, y.astype(np.float64)).astype(np.float32)


def _harmonic_blackman(y: np.ndarray, margin: float = 4) -> np.ndarray:
    """Séparation harmonique via STFT fenêtrée Blackman (lobes secondaires −74 dB
    vs −43 dB pour Hann). Réduit la fuite spectrale entre harmoniques voisines."""
    D      = librosa.stft(y, n_fft=STFT_N, hop_length=HOP, window='blackman')
    D_h, _ = librosa.decompose.hpss(D, margin=margin)
    return librosa.istft(D_h, hop_length=HOP, window='blackman', length=len(y))


# ─── Modèle de données ────────────────────────────────────────────────────────
class TabNote:
    def __init__(self, string: int, fret: int):
        self.string = string   # 0 = e aigu, 5 = E grave
        self.fret   = fret

class TabColumn:
    def __init__(self, timestamp: float = 0.0):
        self.notes: list = []
        self.timestamp   = timestamp

class Tablature:
    def __init__(self, display_midi: list):
        self.display_midi = display_midi   # [64,59,55,50,45,40]
        self.columns: list = []
        self.cursor_col: int = -1          # colonne active pendant la relecture (-1 = aucune)

    def add_note(self, midi: int, ts: float, conf: float) -> bool:
        if conf < 0.20:
            return False
        pos = self._best_pos(midi)
        if pos is None:
            return False
        si, fret = pos
        if self.columns and abs(self.columns[-1].timestamp - ts) < 0.06:
            col = self.columns[-1]
            col.notes = [n for n in col.notes if n.string != si]
        else:
            col = TabColumn(ts)
            self.columns.append(col)
        col.notes.append(TabNote(si, fret))
        return True

    def _best_pos(self, midi: int):
        cands = []
        for idx, om in enumerate(self.display_midi):
            fret = midi - om
            if 0 <= fret <= MAX_FRET:
                cands.append((idx, fret))
        if not cands:
            return None
        cands.sort(key=lambda x: (x[1], -x[0]))
        return cands[0]

    def to_text(self, cpp: int = 36) -> str:
        if not self.columns:
            return self._empty(cpp)
        chunks = [self.columns[i:i+cpp] for i in range(0, len(self.columns), cpp)]
        parts = []
        for ci, chunk in enumerate(chunks):
            cw = self.cursor_col - ci * cpp
            parts.append(self._render(chunk, cw if 0 <= cw < len(chunk) else -1))
        return "\n\n".join(parts)

    def _render(self, chunk: list, cursor_within: int = -1) -> str:
        rows      = [""] * 6
        col_widths = []
        for col in chunk:
            cells = ["-"] * 6
            for n in col.notes:
                cells[n.string] = str(n.fret)
            w = max(len(c) for c in cells)
            col_widths.append(w)
            for i in range(6):
                rows[i] += cells[i].ljust(w, "-") + "-"
        ml    = max((len(r) for r in rows), default=4)
        lines = [f"{STR_LABELS[i]}|{rows[i].ljust(ml,'-')}|" for i in range(6)]
        if 0 <= cursor_within < len(col_widths):
            off        = sum(w + 1 for w in col_widths[:cursor_within])
            cw         = col_widths[cursor_within] + 1
            cursor_row = "-" * off + "▼" * cw + "-" * max(0, ml - off - cw)
            lines.insert(0, f" |{cursor_row.ljust(ml, '-')}|")
        return "\n".join(lines)

    def _empty(self, w: int) -> str:
        return "\n".join(f"{l}|{'-'*w}|" for l in STR_LABELS)

# ─── Worker threads ────────────────────────────────────────────────────────────
class NoteSignals(QObject):
    note      = pyqtSignal(int, float, float)   # midi, conf, ts
    progress  = pyqtSignal(int, str)
    finished  = pyqtSignal()
    error     = pyqtSignal(str)

class FileWorker(QThread):
    def __init__(self, path: str, display_midi: list):
        super().__init__()
        self.path         = path
        self.display_midi = display_midi
        self.signals      = NoteSignals()

    def run(self):
        try:
            sig = self.signals
            sig.progress.emit(5, "Chargement du fichier…")
            ext = os.path.splitext(self.path)[1].lower()
            if ext in (".mp3",".mp4",".m4a",".ogg",".flac",".aac"):
                seg = AudioSegment.from_file(self.path)
                seg = seg.set_channels(1).set_frame_rate(SR)
                raw = np.array(seg.get_array_of_samples(), dtype=np.float32)
                y   = raw / float(2 ** (seg.sample_width * 8 - 1))
            else:
                y, _ = librosa.load(self.path, sr=SR, mono=True)

            sig.progress.emit(15, "Séparation harmonique (Blackman)…")
            y_h = _harmonic_blackman(y, margin=4)

            sig.progress.emit(25, "Filtrage fondamental…")
            y_f = _fund_filter(y_h, SR)

            sig.progress.emit(35, "Détection des onsets (Blackman)…")
            onset_env = librosa.onset.onset_strength(
                y=y_f, sr=SR, hop_length=HOP, n_fft=STFT_N, window='blackman')
            onsets = librosa.onset.onset_detect(
                y=y_f, sr=SR, onset_envelope=onset_env, hop_length=HOP,
                backtrack=True, pre_max=3, post_max=3,
                pre_avg=3, post_avg=5, delta=0.06, wait=4)

            sig.progress.emit(50, "Estimation des hauteurs (pYIN)…")
            f0, _, probs = librosa.pyin(
                y_f, sr=SR,
                fmin=FMIN_HZ * 0.95, fmax=FMAX_HZ * 1.05,
                hop_length=HOP, frame_length=4096, fill_na=None)

            sig.progress.emit(70, "Construction de la tablature…")
            look = int(0.5 * SR / HOP)
            n    = max(len(onsets), 1)
            for i, of in enumerate(onsets):
                sig.progress.emit(70 + int(28*i/n), f"Note {i+1}/{n}…")
                ef = min(of + look, len(f0))
                if ef <= of:
                    continue
                sf0, sp = f0[of:ef], probs[of:ef]
                valid = [(p, q) for p, q in zip(sf0, sp)
                         if p is not None and not np.isnan(p) and q > 0.30]
                if not valid:
                    continue
                ps   = [p for p, _ in valid]
                qs   = [q for _, q in valid]
                midi = int(round(librosa.hz_to_midi(float(np.average(ps, weights=qs)))))
                conf = float(np.mean(qs))
                ts   = librosa.frames_to_time(of, sr=SR, hop_length=HOP)
                sig.note.emit(midi, conf, ts)

            sig.progress.emit(100, "Terminé !")
            sig.finished.emit()
        except Exception as e:
            self.signals.error.emit(str(e))

class RealtimeWorker(QThread):
    def __init__(self, display_midi: list):
        super().__init__()
        self.display_midi = display_midi
        self.signals      = NoteSignals()
        self._stop        = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        aq: queue.Queue = queue.Queue()
        block = int(SR * 0.05)

        def _cb(indata, frames, t, status):
            aq.put(indata[:, 0].copy())

        buf = []
        elapsed   = 0.0
        last_midi = None
        last_ts   = -1.0

        try:
            with sd.InputStream(samplerate=SR, channels=1, dtype="float32",
                                 blocksize=block, callback=_cb):
                while not self._stop.is_set():
                    time.sleep(0.04)
                    chunks = []
                    try:
                        while True:
                            chunks.append(aq.get_nowait())
                    except queue.Empty:
                        pass
                    if not chunks:
                        continue
                    new = np.concatenate(chunks)
                    elapsed += len(new) / SR
                    buf.append(new)
                    total = np.concatenate(buf)
                    if len(total) > int(SR * 1.2):
                        total = total[-int(SR*1.2):]
                        buf   = [total]
                    if len(total) < int(SR * 0.25):
                        continue
                    rms = float(np.sqrt(np.mean(total[-int(SR*0.3):]**2)))
                    if rms < 0.005:
                        last_midi = None
                        continue
                    try:
                        yh = _harmonic_blackman(total, margin=2)
                        yh = _fund_filter(yh, SR)
                        f0 = librosa.yin(yh, fmin=FMIN_HZ*0.95, fmax=FMAX_HZ*1.05,
                                         sr=SR, hop_length=HOP, frame_length=4096)
                        er = librosa.feature.rms(y=yh, hop_length=HOP)[0]
                        n_rec = max(1, int(0.3*SR/HOP))
                        f0r, er2 = f0[-n_rec:], er[-n_rec:]
                        valid = [(p,e) for p,e in zip(f0r, er2)
                                 if FMIN_HZ*0.95 < p < FMAX_HZ*1.05
                                 and not np.isnan(p) and e > 0.01]
                        if len(valid) < 2:
                            continue
                        ps = [p for p,_ in valid]
                        es = [e for _,e in valid]
                        mp = float(np.median(ps))
                        conf = max(0.0, min(1.0,
                            (1.0 - float(np.std(ps))/(mp+1e-9)*5) *
                            float(np.mean(es))/0.05))
                        midi = int(round(librosa.hz_to_midi(mp)))
                        if midi == last_midi and (elapsed - last_ts) < 0.25:
                            continue
                        last_midi = midi
                        last_ts   = elapsed
                        # Timestamp recalé au centre de la fenêtre d'analyse (300 ms)
                        note_ts = max(0.0, elapsed - 0.15)
                        self.signals.note.emit(midi, conf, note_ts)
                    except Exception:
                        pass
        except Exception as e:
            self.signals.error.emit(str(e))

# ─── Worker de lecture ────────────────────────────────────────────────────────
class PlaybackWorker(QThread):
    finished = pyqtSignal()
    error    = pyqtSignal(str)
    progress = pyqtSignal(int)   # index de la colonne en cours

    def __init__(self, columns: list, display_midi: list):
        super().__init__()
        self.columns      = list(columns)
        self.display_midi = list(display_midi)
        self._stop        = threading.Event()

    def stop(self):
        self._stop.set()
        sd.stop()

    @staticmethod
    def _ks_tone(midi: int, duration: float) -> np.ndarray:
        """Karplus-Strong plucked-string synthesis."""
        freq   = float(librosa.midi_to_hz(midi))
        n      = int(duration * SR)
        period = max(2, int(SR / freq))
        buf    = (np.random.randn(period) * 0.5).astype(np.float64)
        out    = np.empty(n, dtype=np.float32)
        head   = 0
        for i in range(n):
            out[i] = float(buf[head])
            nxt    = (head + 1) % period
            buf[head] = 0.996 * 0.5 * (buf[head] + buf[nxt])
            head   = nxt
        return out

    def run(self):
        if not self.columns:
            self.finished.emit()
            return

        # Recalage : premier son à t=0, intervalles préservés (tempo intact)
        t0_col   = self.columns[0].timestamp
        adj_ts   = [col.timestamp - t0_col for col in self.columns]

        total_dur = adj_ts[-1] + 2.0
        audio     = np.zeros(int(total_dur * SR), dtype=np.float32)

        for i, (col, ts) in enumerate(zip(self.columns, adj_ts)):
            if i + 1 < len(adj_ts):
                note_dur = min(adj_ts[i + 1] - ts + 0.15, 1.8)
            else:
                note_dur = 1.8
            note_dur = max(note_dur, 0.12)
            for note in col.notes:
                midi  = self.display_midi[note.string] + note.fret
                tone  = self._ks_tone(midi, note_dur)
                start = int(ts * SR)
                end   = min(start + len(tone), len(audio))
                audio[start:end] += tone[:end - start]

        peak = np.max(np.abs(audio))
        if peak > 0:
            audio *= 0.8 / peak

        cur_col = -1

        try:
            sd.play(audio, SR)
            dur = len(audio) / SR
            t0  = time.time()
            while not self._stop.is_set() and (time.time() - t0) < dur + 0.3:
                elapsed = time.time() - t0
                new_col = 0
                for j, ts in enumerate(adj_ts):
                    if ts <= elapsed:
                        new_col = j
                    else:
                        break
                if new_col != cur_col:
                    cur_col = new_col
                    self.progress.emit(cur_col)
                time.sleep(0.04)
            if self._stop.is_set():
                sd.stop()
            else:
                sd.wait()
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self.finished.emit()


# ─── Dialogue d'accordage ─────────────────────────────────────────────────────
class TuningDialog(QDialog):
    def __init__(self, parent=None, current: dict = None):
        super().__init__(parent)
        self.setWindowTitle("Accordage de la guitare")
        self.setMinimumWidth(460)
        self.result = None
        self._build(current)

    def _build(self, current: dict):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 16, 16, 16)

        # Titre
        title = QLabel("Choisissez l'accordage")
        title.setFont(QFont("Helvetica", 15, QFont.Bold))
        layout.addWidget(title)

        # Préréglages
        row = QHBoxLayout()
        row.addWidget(QLabel("Préréglage :"))
        self._combo = QComboBox()
        self._combo.addItems(list(_PRESETS.keys()))
        self._combo.setCurrentText("Standard  (E A D G B e)")
        self._combo.currentTextChanged.connect(self._on_preset)
        self._combo.setMinimumWidth(300)
        row.addWidget(self._combo)
        layout.addLayout(row)

        # Séparateur
        sep = QFrame(); sep.setFrameShape(QFrame.HLine)
        layout.addWidget(sep)

        # Entrées par corde
        lbl_group = QLabel("Accordage corde par corde  (grave → aigu)")
        lbl_group.setFont(QFont("Helvetica", 10, QFont.Bold))
        layout.addWidget(lbl_group)

        form = QFormLayout()
        form.setSpacing(6)
        labels   = ["6 – E grave", "5 – A", "4 – D", "3 – G", "2 – B", "1 – e aigu"]
        defaults = current["names_low_to_high"] if current else ["E2","A2","D3","G3","B3","E4"]
        self._entries = []
        for lbl, val in zip(labels, defaults):
            e = QLineEdit(val)
            e.setFixedWidth(80)
            form.addRow(lbl, e)
            self._entries.append(e)
        layout.addLayout(form)

        hint = QLabel("Format : NomOctave — ex : E2  F#3  Bb4  Db2")
        hint.setStyleSheet("color: #888; font-size: 11px;")
        layout.addWidget(hint)

        # Boutons
        btns = QHBoxLayout()
        ok_btn = QPushButton("OK")
        ok_btn.setFixedWidth(100)
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self._ok)
        ok_btn.setStyleSheet("background:#1565C0; color:white; padding:6px;")
        cancel_btn = QPushButton("Annuler")
        cancel_btn.setFixedWidth(100)
        cancel_btn.clicked.connect(self.reject)
        btns.addStretch()
        btns.addWidget(ok_btn)
        btns.addWidget(cancel_btn)
        layout.addLayout(btns)

    def _on_preset(self, name: str):
        notes = _PRESETS.get(name, ["E2","A2","D3","G3","B3","E4"])
        for e, n in zip(self._entries, notes):
            e.setText(n)

    def _ok(self):
        raw = [e.text().strip() for e in self._entries]
        try:
            midi_lh = [librosa.note_to_midi(n) for n in raw]
        except Exception as ex:
            QMessageBox.critical(self, "Erreur",
                f"Note invalide : {ex}\nExemples : E2  F#3  Bb4")
            return
        self.result = {
            "names_low_to_high": raw,
            "display_names": list(reversed(raw)),
            "display_midi":  list(reversed(midi_lh)),
        }
        self.accept()

# ─── Fenêtre principale ────────────────────────────────────────────────────────
class MainWindow(QMainWindow):
    _note_sig = pyqtSignal(int, float, float)   # thread-safe

    def __init__(self, tuning: dict):
        super().__init__()
        self.setWindowTitle("GuitarTab Pro — Éditeur de tablatures")
        self.resize(1120, 760)

        self._tuning      = tuning
        self._tab         = Tablature(tuning["display_midi"])
        self._worker      = None
        self._rec         = False
        self._play_worker = None
        self._playing     = False

        self._note_sig.connect(self._on_note)
        self._build_ui()

    # ── Construction UI ───────────────────────────────────────────────────────
    def _build_ui(self):
        self._apply_dark_theme()

        # ── Barre d'outils ──
        tb = self.addToolBar("Main")
        tb.setMovable(False)
        tb.setStyleSheet("QToolBar { background:#2d2d30; border:none; spacing:4px; padding:4px; }")

        self._rec_btn  = self._tb_btn(tb, "⏺  Temps réel",   self._toggle_rt,    "#c62828")
        self._tb_btn(tb,               "📂  Ouvrir fichier",  self._open_file,    "#1565c0")
        self._play_btn = self._tb_btn(tb, "▶  Rejouer",       self._toggle_play,  "#00695c")
        self._tb_btn(tb,               "🗑  Effacer",         self._clear,         "#4a4a4a")
        self._tb_btn(tb,               "💾  Exporter .txt",   self._export,        "#2e7d32")
        self._tb_btn(tb,               "🎸  Accordage…",      self._change_tuning, "#6a1b9a")

        tb.addSeparator()

        # Note courante
        self._dot_lbl  = QLabel("●")
        self._dot_lbl.setFont(QFont("Helvetica", 18))
        self._dot_lbl.setStyleSheet("color:#444; padding:0 4px;")
        self._note_lbl = QLabel("--")
        self._note_lbl.setFont(QFont("Courier New", 14, QFont.Bold))
        self._note_lbl.setStyleSheet("color:#f9c74f; padding:0 6px;")
        tb.addWidget(QLabel("Note :"))
        tb.addWidget(self._note_lbl)
        tb.addWidget(self._dot_lbl)

        tb.addSeparator()
        tstr = "  ".join(self._tuning["names_low_to_high"])
        self._tuning_lbl = QLabel(f"Accordage : {tstr}")
        self._tuning_lbl.setStyleSheet("color:#80deea; padding:0 8px;")
        tb.addWidget(self._tuning_lbl)

        # ── Zone tablature ──
        central = QWidget()
        self.setCentralWidget(central)
        vbox = QVBoxLayout(central)
        vbox.setContentsMargins(6, 4, 6, 4)

        hint = QLabel("Tablature  (zone éditable — corrigez manuellement si nécessaire)")
        hint.setStyleSheet("color:#555; font-size:11px;")
        vbox.addWidget(hint)

        self._editor = QTextEdit()
        self._editor.setFont(QFont("Courier New", 12))
        self._editor.setStyleSheet(
            "QTextEdit { background:#1e1e1e; color:#d4d4d4; "
            "border:none; padding:8px; }")
        self._editor.setLineWrapMode(QTextEdit.NoWrap)
        vbox.addWidget(self._editor)

        self._refresh_tab()

        # ── Menu ──
        mb = self.menuBar()
        fm = mb.addMenu("Fichier")
        fm.addAction(self._action("Ouvrir fichier audio…", self._open_file, "Ctrl+O"))
        fm.addAction(self._action("Exporter tablature…",   self._export,    "Ctrl+S"))
        fm.addSeparator()
        fm.addAction(self._action("Quitter", self.close))

        em = mb.addMenu("Édition")
        em.addAction(self._action("Rejouer la transcription", self._toggle_play, "Space"))
        em.addAction(self._action("Effacer la tablature",     self._clear))
        em.addAction(self._action("Modifier l'accordage…",    self._change_tuning))

        hm = mb.addMenu("Aide")
        hm.addAction(self._action("À propos", self._about))

        # ── Barre de statut ──
        self.statusBar().showMessage(
            "Prêt — ouvrez un fichier audio ou démarrez l'écoute temps réel.")
        self.statusBar().setStyleSheet(
            "QStatusBar { background:#007acc; color:white; }")

    def _tb_btn(self, tb, text: str, slot, color: str) -> QPushButton:
        btn = QPushButton(text)
        btn.clicked.connect(slot)
        btn.setStyleSheet(
            f"QPushButton {{ background:{color}; color:white; "
            f"border:none; padding:6px 12px; font-size:12px; }}"
            f"QPushButton:hover {{ background:{color}dd; }}")
        tb.addWidget(btn)
        return btn

    def _action(self, label: str, slot, shortcut: str = None) -> QAction:
        a = QAction(label, self)
        a.triggered.connect(slot)
        if shortcut:
            a.setShortcut(shortcut)
        return a

    def _apply_dark_theme(self):
        self.setStyleSheet("""
            QMainWindow, QWidget { background:#252526; color:#d4d4d4; }
            QMenuBar  { background:#2d2d30; color:#d4d4d4; }
            QMenuBar::item:selected { background:#094771; }
            QMenu     { background:#2d2d30; color:#d4d4d4; }
            QMenu::item:selected    { background:#094771; }
            QDialog   { background:#2d2d30; color:#d4d4d4; }
            QLabel    { color:#d4d4d4; }
            QLineEdit { background:#3c3c3c; color:#d4d4d4; border:1px solid #555;
                        padding:3px; }
            QComboBox { background:#3c3c3c; color:#d4d4d4; border:1px solid #555;
                        padding:3px; }
            QComboBox QAbstractItemView { background:#3c3c3c; color:#d4d4d4; }
            QPushButton { background:#4a4a4a; color:#d4d4d4; border:none; padding:5px 10px; }
            QPushButton:hover { background:#5a5a5a; }
        """)

    # ── Callbacks audio ───────────────────────────────────────────────────────
    def _on_note(self, midi: int, conf: float, ts: float):
        added = self._tab.add_note(midi, ts, conf)
        if not added:
            return
        try:
            name = librosa.midi_to_note(midi)
        except Exception:
            name = f"#{midi}"
        self._note_lbl.setText(name)
        if conf > 0.65:
            col = "#00e676"
        elif conf > 0.40:
            col = "#ffab40"
        else:
            col = "#ef5350"
        self._dot_lbl.setStyleSheet(f"color:{col}; padding:0 4px;")
        self._refresh_tab()

    def _refresh_tab(self):
        pos = self._editor.verticalScrollBar().value()
        at_bottom = pos == self._editor.verticalScrollBar().maximum()
        self._editor.setPlainText(self._tab.to_text())
        if at_bottom:
            self._editor.moveCursor(QTextCursor.End)

    # ── Temps réel ────────────────────────────────────────────────────────────
    def _toggle_rt(self):
        if self._rec:
            self._stop_rt()
        else:
            self._start_rt()

    def _start_rt(self):
        self._worker = RealtimeWorker(self._tuning["display_midi"])
        self._worker.signals.note.connect(
            lambda m,c,t: self._note_sig.emit(m,c,t))
        self._worker.signals.error.connect(
            lambda e: QMessageBox.critical(self, "Erreur audio", e))
        self._worker.start()
        self._rec = True
        self._rec_btn.setText("⏹  Arrêter l'écoute")
        self._rec_btn.setStyleSheet(
            "QPushButton { background:#424242; color:white; "
            "border:none; padding:6px 12px; font-size:12px; }")
        self._dot_lbl.setStyleSheet("color:#ff1744; padding:0 4px;")
        self.statusBar().showMessage("Écoute en cours… Jouez de la guitare !")

    def _stop_rt(self):
        if self._worker:
            self._worker.stop()
            self._worker.wait(3000)
            self._worker = None
        self._rec = False
        self._rec_btn.setText("⏺  Temps réel")
        self._rec_btn.setStyleSheet(
            "QPushButton { background:#c62828; color:white; "
            "border:none; padding:6px 12px; font-size:12px; }")
        self._dot_lbl.setStyleSheet("color:#444; padding:0 4px;")
        self.statusBar().showMessage("Écoute arrêtée.")

    # ── Fichier ───────────────────────────────────────────────────────────────
    def _open_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Ouvrir un fichier audio", "",
            "Audio (*.mp3 *.mp4 *.m4a *.wav *.ogg *.flac *.aac);;"
            "MP3 (*.mp3);;WAV (*.wav);;MP4/M4A (*.mp4 *.m4a);;Tous (*.*)")
        if not path:
            return

        prog = QProgressDialog("Analyse…", "Annuler", 0, 100, self)
        prog.setWindowTitle("Traitement audio")
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        prog.setValue(0)

        worker = FileWorker(path, self._tuning["display_midi"])
        worker.signals.note.connect(
            lambda m,c,t: self._note_sig.emit(m,c,t))
        worker.signals.progress.connect(
            lambda v,m: (prog.setValue(v), prog.setLabelText(m)))
        worker.signals.finished.connect(lambda: (
            prog.close(),
            self.statusBar().showMessage(
                f"Transcription terminée : {os.path.basename(path)}")))
        worker.signals.error.connect(lambda e: (
            prog.close(),
            QMessageBox.critical(self, "Erreur", f"Traitement impossible :\n{e}")))
        worker.start()
        self._file_worker = worker   # keep reference

    # ── Export ────────────────────────────────────────────────────────────────
    def _export(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Exporter la tablature", "",
            "Texte (*.txt);;Tous (*.*)")
        if not path:
            return
        try:
            tstr = "  ".join(self._tuning["names_low_to_high"])
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"Accordage : {tstr}\n{'='*60}\n\n")
                f.write(self._editor.toPlainText())
            self.statusBar().showMessage(f"Exporté → {path}")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Export impossible :\n{e}")

    # ── Divers ────────────────────────────────────────────────────────────────
    def _clear(self):
        if QMessageBox.question(self, "Confirmer",
            "Effacer toute la tablature ?",
            QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            self._tab.columns.clear()
            self._refresh_tab()
            self.statusBar().showMessage("Tablature effacée.")

    def _change_tuning(self):
        if self._rec:
            QMessageBox.warning(self, "Attention",
                "Arrêtez l'enregistrement avant de changer l'accordage.")
            return
        dlg = TuningDialog(self, current=self._tuning)
        if dlg.exec_() == QDialog.Accepted and dlg.result:
            self._tuning = dlg.result
            self._tab = Tablature(self._tuning["display_midi"])
            self._refresh_tab()
            tstr = "  ".join(self._tuning["names_low_to_high"])
            self._tuning_lbl.setText(f"Accordage : {tstr}")
            self.statusBar().showMessage(f"Accordage changé : {tstr}")

    def _about(self):
        QMessageBox.information(self, "À propos",
            "GuitarTab Pro\n\n"
            "Éditeur de tablatures avec transcription audio\n"
            "Algorithmes : YIN / pYIN (librosa)\n\n"
            "Formats : WAV, MP3, MP4, M4A, OGG, FLAC\n"
            "(MP3/MP4 nécessitent ffmpeg)\n\n"
            "Ctrl+O  Ouvrir    Ctrl+S  Exporter")

    # ── Lecture de la tablature ───────────────────────────────────────────────
    def _toggle_play(self):
        if self._playing:
            self._stop_play()
        else:
            self._start_play()

    def _start_play(self):
        if not self._tab.columns:
            QMessageBox.information(self, "Info", "Aucune note à rejouer.")
            return
        self._play_worker = PlaybackWorker(
            self._tab.columns, self._tuning["display_midi"])
        self._play_worker.finished.connect(self._on_play_finished)
        self._play_worker.progress.connect(self._on_play_progress)
        self._play_worker.error.connect(
            lambda e: QMessageBox.critical(self, "Erreur lecture", e))
        self._play_worker.start()
        self._playing = True
        self._play_btn.setText("⏹  Arrêter")
        self._play_btn.setStyleSheet(
            "QPushButton { background:#424242; color:white; "
            "border:none; padding:6px 12px; font-size:12px; }")
        self.statusBar().showMessage(
            f"Lecture en cours… ({len(self._tab.columns)} notes)")

    def _on_play_progress(self, col_idx: int):
        self._tab.cursor_col = col_idx
        # Re-rendu sans toucher à la position de scroll, sauf pour suivre le curseur
        self._editor.setPlainText(self._tab.to_text())
        cpp       = 36
        chunk_idx = col_idx // cpp
        line_num  = chunk_idx * 7   # 6 lignes + 1 ligne vide entre chunks
        block     = self._editor.document().findBlockByNumber(line_num)
        if block.isValid():
            self._editor.setTextCursor(QTextCursor(block))
            self._editor.ensureCursorVisible()

    def _stop_play(self):
        if self._play_worker:
            self._play_worker.stop()
            self._play_worker.wait(3000)
            self._play_worker = None
        self._playing        = False
        self._tab.cursor_col = -1
        self._refresh_tab()
        self._play_btn.setText("▶  Rejouer")
        self._play_btn.setStyleSheet(
            "QPushButton { background:#00695c; color:white; "
            "border:none; padding:6px 12px; font-size:12px; }")
        self.statusBar().showMessage("Lecture arrêtée.")

    def _on_play_finished(self):
        self._play_worker    = None
        self._playing        = False
        self._tab.cursor_col = -1
        self._refresh_tab()
        self._play_btn.setText("▶  Rejouer")
        self._play_btn.setStyleSheet(
            "QPushButton { background:#00695c; color:white; "
            "border:none; padding:6px 12px; font-size:12px; }")
        self.statusBar().showMessage("Lecture terminée.")

    def closeEvent(self, event):
        if self._rec:
            self._stop_rt()
        if self._playing:
            self._stop_play()
        event.accept()

# ─── Point d'entrée ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("GuitarTab Pro")

    # Sélection de l'accordage
    dlg = TuningDialog()
    if dlg.exec_() != QDialog.Accepted or not dlg.result:
        tuning = {
            "names_low_to_high": list(_STD_NAMES),
            "display_names":     list(reversed(_STD_NAMES)),
            "display_midi":      list(reversed(_STD_MIDI)),
        }
    else:
        tuning = dlg.result

    win = MainWindow(tuning)
    win.show()
    sys.exit(app.exec_())
