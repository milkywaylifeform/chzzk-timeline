#!/usr/bin/env python3
"""노래방송 타임라인 편집기.

치지직 다시보기 주소(또는 영상 파일)를 넣으면 영상을 저장하지 않고 곡 시작
시각을 자동으로 찾고, 그 자리를 들어 보면서 고치고 저장할 수 있다.

실행:
    python song_timeline_gui.py
    python song_timeline_gui.py https://chzzk.naver.com/video/12345
"""
import os
import shutil
import sys
import tempfile

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMessageBox, QProgressBar,
                               QPushButton, QSlider, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import song_timeline as st

COL_START, COL_LENGTH, COL_NOTE = 0, 1, 2


def length_text(sec):
    return "%d:%02d" % (sec // 60, sec % 60) if sec else ""


class AnalyzeThread(QThread):
    resolved = Signal(object, str, int)     # 입력(경로/주소/HlsStream), 제목, 길이(초)
    progress = Signal(int)                  # 분석한 위치(초)
    done = Signal(list, float)              # 구간 목록, 기준값
    failed = Signal(str)

    def __init__(self, target):
        super().__init__()
        self.target = target
        self.stop = False

    def run(self):
        try:
            source, title, duration = st.resolve_source(self.target)
            self.resolved.emit(source, title, int(duration))
            entries, threshold = st.analyze(
                source, progress=lambda sec: self.progress.emit(int(sec)),
                should_stop=lambda: self.stop)
            self.done.emit(entries, threshold)
        except st.Cancelled:
            self.failed.emit("")
        except st.TimelineError as e:
            self.failed.emit(str(e))
        except Exception as e:
            self.failed.emit("예상하지 못한 오류: %s" % e)


class TimelineEditor(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("노래 타임라인 편집기")
        self.resize(760, 720)
        self.worker = None
        self.title = ""
        self.duration = 0
        self.dirty = False
        self.filling = False
        self.seeking = False
        # 미리듣기 상태. HLS 다시보기는 통째로 열 수 없어서 듣는 자리 주변만
        # 잠깐씩 받아 임시 WAV로 재생한다. offset은 지금 열린 음원의 0초가
        # 영상의 몇 초인지, pending은 아직 받지 않은 이동 목표다.
        # (새로 연 음원에서 바로 위치를 옮기면 무시되는 일이 있어, 구간은 항상
        # 듣고 싶은 자리에서 시작하도록 받는다.)
        self.source = None
        self.offset = 0.0
        self.pending = None
        self.window_count = 0
        self.window_path = None
        self.temp_dir = tempfile.mkdtemp(prefix="song_timeline_")

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)

        root = QVBoxLayout(self)

        # 주소 입력
        row = QHBoxLayout()
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("치지직 다시보기 주소 (https://chzzk.naver.com/video/...) 또는 영상 파일 경로")
        self.file_button = QPushButton("파일...")
        self.analyze_button = QPushButton("자동 분석")
        self.open_button = QPushButton("분석 없이 열기")
        self.open_button.setToolTip("자동 분석을 건너뛰고 재생만 준비합니다. 타임스탬프를 직접 찍을 때 씁니다.")
        for w in (self.target_edit, self.file_button, self.analyze_button, self.open_button):
            row.addWidget(w)
        root.addLayout(row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)
        self.status = QLabel("주소를 넣고 [자동 분석]을 누르세요.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        # 목록
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["시작", "길이", "곡 제목 / 메모"])
        self.table.horizontalHeader().setSectionResizeMode(COL_NOTE, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)
        root.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.add_button = QPushButton("현재 위치에 추가")
        self.add_button.setToolTip("지금 재생 중인 위치를 새 타임스탬프로 찍습니다. (Ctrl+Enter)")
        self.set_button = QPushButton("선택 행을 현재 위치로")
        self.set_button.setToolTip("선택한 행의 시작 시각을 지금 재생 위치로 바꿉니다.")
        self.delete_button = QPushButton("선택 행 삭제")
        self.sort_button = QPushButton("시간순 정렬")
        self.load_button = QPushButton("불러오기...")
        self.save_button = QPushButton("저장...")
        for w in (self.add_button, self.set_button, self.delete_button, self.sort_button):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.load_button)
        row.addWidget(self.save_button)
        root.addLayout(row)

        # 미리듣기
        row = QHBoxLayout()
        self.play_button = QPushButton("재생")
        self.back_button = QPushButton("-5초")
        self.forward_button = QPushButton("+5초")
        self.slider = QSlider(Qt.Horizontal)
        self.position_label = QLabel("0:00:00 / 0:00:00")
        for w in (self.play_button, self.back_button, self.forward_button):
            row.addWidget(w)
        row.addWidget(self.slider, 1)
        row.addWidget(self.position_label)
        root.addLayout(row)
        root.addWidget(QLabel("행을 선택하면 그 시각으로 이동합니다. [재생]으로 들어 보고, "
                              "시작 시각과 메모 칸은 더블클릭해서 고칩니다."))

        self.file_button.clicked.connect(self.choose_file)
        self.analyze_button.clicked.connect(self.start_or_cancel)
        self.open_button.clicked.connect(self.open_without_analysis)
        self.target_edit.returnPressed.connect(self.start_or_cancel)
        self.add_button.clicked.connect(self.add_at_position)
        self.set_button.clicked.connect(self.set_selected_to_position)
        self.delete_button.clicked.connect(self.delete_selected)
        self.sort_button.clicked.connect(self.sort_rows)
        self.load_button.clicked.connect(self.load_file)
        self.save_button.clicked.connect(self.save_file)
        self.play_button.clicked.connect(self.toggle_play)
        self.back_button.clicked.connect(lambda: self.seek_by(-5))
        self.forward_button.clicked.connect(lambda: self.seek_by(5))
        self.table.itemChanged.connect(self.on_item_changed)
        self.table.itemSelectionChanged.connect(self.on_selection_changed)
        self.slider.sliderPressed.connect(lambda: setattr(self, "seeking", True))
        self.slider.sliderReleased.connect(self.on_slider_released)
        self.player.positionChanged.connect(self.on_position)
        self.player.durationChanged.connect(self.on_duration)
        self.player.playbackStateChanged.connect(self.on_playback_state)
        self.player.mediaStatusChanged.connect(self.on_media_status)
        self.player.errorOccurred.connect(lambda _e, text: self.status.setText("재생 오류: %s" % text))
        QShortcut(QKeySequence("Ctrl+Return"), self, self.add_at_position)
        QShortcut(QKeySequence("Ctrl+S"), self, self.save_file)

    # ---- 분석 ----
    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "영상 파일 선택")
        if path:
            self.target_edit.setText(path)

    def start_or_cancel(self):
        if self.worker:
            self.worker.stop = True
            self.status.setText("취소하는 중...")
            return
        target = self.target_edit.text().strip()
        if not target:
            return
        if self.table.rowCount() and not self.confirm("지금 목록을 지우고 새로 분석할까요?"):
            return
        self.worker = AnalyzeThread(target)
        self.worker.resolved.connect(self.on_resolved)
        self.worker.progress.connect(self.on_progress)
        self.worker.done.connect(self.on_done)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.on_thread_finished)
        self.analyze_button.setText("취소")
        self.open_button.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.status.setText("다시보기 정보를 가져오는 중...")
        self.worker.start()

    def open_without_analysis(self):
        target = self.target_edit.text().strip()
        if not target:
            return
        try:
            source, title, duration = st.resolve_source(target)
        except st.TimelineError as e:
            QMessageBox.warning(self, "열 수 없음", str(e))
            return
        self.on_resolved(source, title, int(duration))
        self.status.setText("%s - 재생하면서 [현재 위치에 추가]로 타임스탬프를 찍으세요." % title)

    def on_resolved(self, source, title, duration):
        self.title, self.duration = title, duration
        self.setWindowTitle("노래 타임라인 편집기 - %s" % title)
        if duration:
            self.progress_bar.setRange(0, duration)
        self.source, self.offset, self.pending = source, 0.0, None
        self.player.stop()
        if self.is_hls():
            self.player.setSource(QUrl())
            self.pending = 0
            self.duration = self.duration or int(source.duration)
            self.slider.setRange(0, self.duration)
            self.show_position(0)
        elif source.startswith(("http://", "https://")):
            self.player.setSource(QUrl(source))
        else:
            self.player.setSource(QUrl.fromLocalFile(os.path.abspath(source)))

    def on_progress(self, sec):
        if self.duration:
            self.progress_bar.setValue(min(sec, self.duration))
            self.status.setText("오디오 분석 중... %s / %s" % (st.fmt(sec), st.fmt(self.duration)))
        else:
            self.status.setText("오디오 분석 중... %s" % st.fmt(sec))

    def on_done(self, entries, threshold):
        self.fill(entries)
        self.dirty = True
        flagged = sum(1 for e in entries if e["note"].startswith("?"))
        text = "구간 %d개를 찾았습니다 (기준 %.1f dB)." % (len(entries), threshold)
        if flagged:
            text += " '?' 표시 %d개는 들어 보고 확인하세요." % flagged
        self.status.setText(text)

    def on_failed(self, message):
        self.status.setText(message.splitlines()[0] if message else "분석을 취소했습니다.")
        if message:
            QMessageBox.warning(self, "분석 실패", message)

    def on_thread_finished(self):
        self.worker = None
        self.analyze_button.setText("자동 분석")
        self.open_button.setEnabled(True)
        self.progress_bar.setVisible(False)

    # ---- 목록 ----
    def fill(self, entries):
        self.filling = True
        self.table.setRowCount(0)
        for e in entries:
            self.insert_row(self.table.rowCount(), e)
        self.filling = False

    def insert_row(self, row, entry):
        was_filling, self.filling = self.filling, True
        self.table.insertRow(row)
        start = QTableWidgetItem(st.fmt(entry["start"]))
        start.setData(Qt.UserRole, entry["start"])
        length = QTableWidgetItem(length_text(entry.get("length", 0)))
        length.setData(Qt.UserRole, entry.get("length", 0))
        length.setFlags(length.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(row, COL_START, start)
        self.table.setItem(row, COL_LENGTH, length)
        self.table.setItem(row, COL_NOTE, QTableWidgetItem(entry.get("note", "")))
        self.filling = was_filling

    def entries(self):
        result = []
        for row in range(self.table.rowCount()):
            result.append({"start": self.table.item(row, COL_START).data(Qt.UserRole),
                           "length": self.table.item(row, COL_LENGTH).data(Qt.UserRole),
                           "note": self.table.item(row, COL_NOTE).text().strip()})
        return result

    def on_item_changed(self, item):
        if self.filling:
            return
        self.dirty = True
        if item.column() != COL_START:
            return
        sec = st.parse_time(item.text())
        self.filling = True
        if sec is None:
            item.setText(st.fmt(item.data(Qt.UserRole)))    # 잘못된 입력은 되돌림
            self.status.setText("시작 시각은 1:23:45 형식으로 적어 주세요.")
        else:
            item.setData(Qt.UserRole, sec)
            item.setText(st.fmt(sec))
            self.clear_length(item.row())
        self.filling = False

    def clear_length(self, row):
        """시작 시각을 손으로 바꾸면 자동으로 잰 길이는 더 이상 맞지 않는다."""
        length = self.table.item(row, COL_LENGTH)
        length.setData(Qt.UserRole, 0)
        length.setText("")

    def selected_row(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def position_sec(self):
        """지금 듣고 있는(또는 이동해 둔) 위치를 영상 기준 초로."""
        if self.pending is not None:
            return int(self.pending)
        return int(self.offset + self.player.position() / 1000)

    def add_at_position(self):
        sec = self.position_sec()
        row = 0
        while row < self.table.rowCount() and self.table.item(row, COL_START).data(Qt.UserRole) <= sec:
            row += 1
        self.insert_row(row, {"start": sec, "length": 0, "note": ""})
        self.dirty = True
        self.table.selectRow(row)
        self.table.editItem(self.table.item(row, COL_NOTE))

    def set_selected_to_position(self):
        row = self.selected_row()
        if row < 0:
            return
        item = self.table.item(row, COL_START)
        item.setText(st.fmt(self.position_sec()))   # on_item_changed가 나머지를 처리

    def delete_selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self.dirty = True

    def sort_rows(self):
        self.fill(sorted(self.entries(), key=lambda e: e["start"]))
        self.dirty = True

    # ---- 파일 ----
    def default_path(self):
        return (self.title or "타임라인") + " 타임라인.txt"

    def load_file(self):
        if self.table.rowCount() and self.dirty and not self.confirm("저장하지 않은 목록을 버리고 불러올까요?"):
            return
        path, _ = QFileDialog.getOpenFileName(self, "타임라인 불러오기", "", "텍스트 (*.txt);;모든 파일 (*)")
        if not path:
            return
        with open(path, encoding="utf-8") as f:
            entries = st.parse_entries(f.read())
        if not entries:
            QMessageBox.warning(self, "불러오기", "타임스탬프 줄을 찾지 못했습니다.")
            return
        self.fill(entries)
        self.dirty = False
        self.status.setText("%d개를 불러왔습니다: %s" % (len(entries), path))

    def save_file(self):
        path, _ = QFileDialog.getSaveFileName(self, "타임라인 저장", self.default_path(), "텍스트 (*.txt)")
        if not path:
            return False
        lines = st.format_entries(self.entries())
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
        self.dirty = False
        self.status.setText("저장했습니다: %s" % path)
        return True

    def confirm(self, question):
        return QMessageBox.question(self, "확인", question) == QMessageBox.Yes

    # ---- 미리듣기 ----
    WINDOW_LENGTH = 120

    def is_hls(self):
        return isinstance(self.source, st.HlsStream)

    def total_sec(self):
        return self.duration or self.player.duration() // 1000

    def window_covers(self, sec):
        end = self.offset + self.player.duration() / 1000
        return not self.player.source().isEmpty() and self.offset <= sec < end - 1

    def load_window(self, sec):
        """HLS에서 sec 초부터 한 구간을 받아 재생할 수 있게 연다. 실패하면 False."""
        self.window_count += 1
        path = os.path.join(self.temp_dir, "window_%d.wav" % self.window_count)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.source.export_wav(sec, self.WINDOW_LENGTH, path)
        except st.TimelineError as e:
            self.status.setText(str(e).splitlines()[0])
            return False
        finally:
            QApplication.restoreOverrideCursor()
        old_path, self.window_path = self.window_path, path
        self.offset, self.pending = sec, None
        self.player.setSource(QUrl.fromLocalFile(path))
        if old_path and os.path.exists(old_path):
            os.remove(old_path)
        return True

    def seek_to(self, sec):
        if self.source is None:
            return
        sec = max(0, sec)
        if self.total_sec():
            sec = min(sec, self.total_sec())
        if not self.is_hls():
            self.player.setPosition(int(sec * 1000))
        elif self.window_covers(sec):
            self.pending = None
            self.player.setPosition(int((sec - self.offset) * 1000))
        elif self.player.playbackState() == QMediaPlayer.PlayingState:
            if self.load_window(sec):
                self.player.play()
        else:
            self.pending = sec          # 재생을 누를 때 받는다
            self.show_position(sec)

    def on_selection_changed(self):
        row = self.selected_row()
        if row >= 0:
            self.seek_to(self.table.item(row, COL_START).data(Qt.UserRole))

    def toggle_play(self):
        if self.source is None:
            self.status.setText("먼저 주소를 넣고 [자동 분석]이나 [분석 없이 열기]를 누르세요.")
        elif self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif self.pending is not None and not self.load_window(self.pending):
            return
        else:
            self.player.play()

    def seek_by(self, sec):
        self.seek_to(self.position_sec() + sec)

    def on_slider_released(self):
        self.seeking = False
        self.seek_to(self.slider.value())

    def show_position(self, sec):
        if not self.seeking:
            self.slider.setValue(int(sec))
        self.position_label.setText("%s / %s" % (st.fmt(sec), st.fmt(self.total_sec())))

    def on_position(self, _ms):
        if self.pending is None:
            self.show_position(self.position_sec())

    def on_duration(self, ms):
        if not self.is_hls():
            self.slider.setRange(0, ms // 1000)

    def on_media_status(self, status):
        # HLS 구간이 끝나면 다음 구간을 이어서 받는다.
        if status == QMediaPlayer.EndOfMedia and self.is_hls():
            end = self.offset + self.player.duration() / 1000
            if end < self.total_sec() - 1 and self.load_window(end):
                self.player.play()

    def on_playback_state(self, state):
        self.play_button.setText("일시정지" if state == QMediaPlayer.PlayingState else "재생")

    def closeEvent(self, event):
        if self.dirty and self.table.rowCount() and not self.confirm("저장하지 않은 변경이 있습니다. 그냥 닫을까요?"):
            event.ignore()
            return
        if self.worker:
            self.worker.stop = True
            self.worker.wait(5000)
        self.player.stop()
        self.player.setSource(QUrl())
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        event.accept()


def main():
    app = QApplication(sys.argv)
    window = TimelineEditor()
    if len(sys.argv) > 1:
        window.target_edit.setText(sys.argv[1])
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
