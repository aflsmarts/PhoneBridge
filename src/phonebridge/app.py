"""Composition root: builds the object graph and starts the GUI.

This is the only place that knows about every layer. Everything else receives its
dependencies through constructors, which keeps the pieces testable in isolation.
"""

from __future__ import annotations

import logging
import sys

from phonebridge import APP_NAME, __version__
from phonebridge.devices.adb import Adb
from phonebridge.devices.adb_setup import find_adb
from phonebridge.devices.android import AndroidDetector
from phonebridge.devices.iphone import IPhoneDetector
from phonebridge.devices.iphone_backup import PyMobileDeviceBackupBackend
from phonebridge.logging_setup import setup_logging
from phonebridge.paths import default_work_dir
from phonebridge.services.backup_service import BackupService
from phonebridge.services.device_monitor import DeviceMonitor, Readiness

log = logging.getLogger(__name__)


class AdbProvider:
    """Returns an :class:`Adb` once platform-tools are available, caching it."""

    def __init__(self):
        self._adb: Adb | None = None

    def __call__(self) -> Adb | None:
        if self._adb is None:
            path = find_adb()
            if path:
                log.info("Using ADB at %s", path)
                self._adb = Adb(path)
        return self._adb


def build_monitor() -> DeviceMonitor:
    return DeviceMonitor(IPhoneDetector(), AndroidDetector(AdbProvider()))


def parse_args(argv: list[str]):
    import argparse

    from phonebridge.simulator.demo import add_arguments

    parser = argparse.ArgumentParser(prog="phonebridge", description="Move data from an iPhone "
                                     "to an Android phone.")
    add_arguments(parser)
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument("--self-test", nargs="?", const="", metavar="REPORT",
                        help="Check this install without phones, write the result to REPORT "
                             "(default: phonebridge-self-test.txt in the temp folder) and exit")
    args, _qt_args = parser.parse_known_args(argv[1:])
    return args


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv
    args = parse_args(argv)
    if args.self_test is not None:
        from phonebridge import selftest

        return selftest.run(args.self_test or None)

    from pathlib import Path

    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from phonebridge.paths import app_data_dir
    from phonebridge.services.transfer_service import TransferService
    from phonebridge.ui import theme
    from phonebridge.ui.dialogs import ask_password, show_whatsapp_guide
    from phonebridge.ui.main_window import STEP_BACKUP, STEP_CHOOSE, STEP_CONNECT, MainWindow
    from phonebridge.ui.screens.backup import BackupFlow, BackupFlowHooks
    from phonebridge.ui.transfer_flow import TransferFlow, TransferHooks
    from phonebridge.ui.workers import AdbDownloader, DevicePoller

    log_path = setup_logging()
    log.info("%s %s starting on %s", APP_NAME, __version__, sys.platform)

    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    icon = Path(__file__).resolve().parent / "ui" / "assets" / "phonebridge.png"
    if icon.is_file():
        from PySide6.QtGui import QIcon

        app.setWindowIcon(QIcon(str(icon)))
    theme.apply(app)

    demo = None
    if args.simulate:
        from phonebridge.simulator.demo import DemoEnvironment, options_from

        demo = DemoEnvironment(options_from(args))
        monitor = demo.monitor()
        backup_backend = demo.iphone
        restore_backend = demo.iphone
        info_backend = demo.iphone
        files_backend = demo.iphone_files
        apps_backend = demo.iphone
        diagnostics_backend = demo.iphone
        screen_backend = demo.iphone
        tools_folder = demo.root / "tools"
        work_dir = demo.work_dir
        adb_provider = lambda: demo.adb  # noqa: E731
    else:
        adb_provider = AdbProvider()
        monitor = DeviceMonitor(IPhoneDetector(), AndroidDetector(adb_provider))
        backup_backend = PyMobileDeviceBackupBackend()
        from phonebridge.devices.iphone_restore import PyMobileDeviceRestoreBackend

        restore_backend = PyMobileDeviceRestoreBackend()
        from phonebridge.devices.iphone_info import PyMobileDeviceInfoBackend

        info_backend = PyMobileDeviceInfoBackend()
        from phonebridge.devices.iphone_files import PyMobileDeviceFilesBackend

        files_backend = PyMobileDeviceFilesBackend()
        from phonebridge.devices.app_list import PyMobileDeviceAppsBackend

        apps_backend = PyMobileDeviceAppsBackend()
        from phonebridge.devices.iphone_diagnostics import PyMobileDeviceDiagnosticsBackend

        diagnostics_backend = PyMobileDeviceDiagnosticsBackend()
        from phonebridge.paths import tools_dir
        from phonebridge.services.mirror_service import PyMobileDeviceScreenBackend

        screen_backend = PyMobileDeviceScreenBackend()
        tools_folder = tools_dir()
        work_dir = default_work_dir()

    window = MainWindow(log_path=str(log_path))
    if demo is not None:
        window.setWindowTitle("PhoneBridge (demo with simulated phones)")
    poller = DevicePoller(monitor)
    poller.snapshot.connect(window.show_snapshot)
    window.connect_screen.check_again.connect(poller.poll_now)

    def choose_folder(title: str) -> Path | None:
        chosen = QFileDialog.getExistingDirectory(window, title)
        return Path(chosen) if chosen else None

    def confirm(title: str, text: str) -> bool:
        answer = QMessageBox.question(window, title, text)
        return answer == QMessageBox.StandardButton.Yes

    def set_polling(on: bool) -> None:
        if on:
            poller.resume()
        else:
            poller.pause()

    backup_service = BackupService(backup_backend, work_dir)
    backup_hooks = BackupFlowHooks(
        ask_password=lambda error: ask_password(window, error),
        choose_folder=choose_folder,
        confirm=confirm,
        set_device_polling=set_polling,
    )
    if demo is not None:
        backup_hooks.open_backup = demo.open_backup
    backup_flow = BackupFlow(window.backup_screen, backup_service, backup_hooks)

    def make_target(android):
        from phonebridge.devices.android_target import AndroidTarget

        adb = adb_provider()
        if adb is None:
            from phonebridge.domain import guidance
            from phonebridge.domain.guidance import PhoneBridgeError

            raise PhoneBridgeError(guidance.ADB_MISSING)
        return AndroidTarget(adb, android.serial, android.sdk)

    def delete_backup(opened) -> None:
        info = opened.backup.info
        backup_flow.release_backup()
        backup_service.delete_backup(info.udid or info.folder.name, info.folder, user_confirmed=True)

    if demo is not None:
        # Clicking Resume in the demo plugs the simulated cable back in first.
        window.transfer_screen.resume_clicked.connect(demo.plug_android_back_in)
    transfer_flow = TransferFlow(
        window.choose_screen, window.review_screen, window.transfer_screen, window.done_screen,
        TransferService(work_dir),
        TransferHooks(
            make_target=make_target,
            confirm=confirm,
            set_device_polling=set_polling,
            open_path=lambda path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))),
            delete_backup=delete_backup,
            reports_dir=(demo.root if demo else app_data_dir()) / "reports",
            show_whatsapp_guide=lambda android: show_whatsapp_guide(window, android),
        ),
    )
    transfer_flow.navigate.connect(window.go_to)
    transfer_flow.back_to_backup.connect(
        lambda: window.go_to(STEP_CONNECT if transfer_flow.opened is not None
                             and transfer_flow.opened.kind == "android" else STEP_BACKUP))
    transfer_flow.finished.connect(window.close)
    poller.snapshot.connect(lambda snapshot: transfer_flow.update_android(snapshot.android))

    from phonebridge.domain.routes import Route
    from phonebridge.services.restore_service import RestoreService
    from phonebridge.ui.iphone_move import IPhoneMoveFlow, IPhoneMoveHooks
    from phonebridge.ui.main_window import PAGE_IPHONE_MOVE

    def delete_iphone_backup(info) -> None:
        backup_flow.release_backup()
        backup_service.delete_backup(info.udid or info.folder.name, info.folder, user_confirmed=True)

    move_flow = IPhoneMoveFlow(window.iphone_move_screen, RestoreService(restore_backend),
                               IPhoneMoveHooks(
                                   confirm=confirm,
                                   ask_password=lambda error: ask_password(window, error),
                                   set_device_polling=set_polling,
                                   delete_backup=delete_iphone_backup))
    move_flow.back.connect(lambda: window.go_to(STEP_BACKUP))
    move_flow.check_again.connect(poller.poll_now)
    move_flow.finished.connect(window.close)
    poller.snapshot.connect(move_flow.update)

    def go_to_transfer(opened) -> None:
        android = window.connect_screen.snapshot.android if window.connect_screen.snapshot else None
        if opened is None:
            return
        if window.connect_screen.route is Route.IPHONE_TO_IPHONE:
            info = opened.backup.info
            window.go_to(PAGE_IPHONE_MOVE)
            move_flow.begin(info, backup_flow.iphone.udid if backup_flow.iphone else info.udid,
                            window.connect_screen.snapshot)
            return
        if android is None:
            QMessageBox.information(window, "Plug in the Android phone",
                                    "Connect the Android phone again to choose what to move.")
            window.go_to(STEP_CONNECT)
            return
        transfer_flow.begin(opened, android)

    backup_flow.finished.connect(go_to_transfer)

    def go_to_backup() -> None:
        snapshot = window.connect_screen.snapshot
        if snapshot is None or snapshot.readiness is not Readiness.READY or snapshot.iphone is None:
            return
        window.go_to(STEP_BACKUP)
        backup_flow.begin(snapshot.iphone)

    from phonebridge.ui.android_start import AndroidStart

    android_start = AndroidStart(adb_provider)

    def on_route(route: Route) -> None:
        window.sidebar.set_step_name(STEP_BACKUP, route.second_step)
        window.sidebar.set_step_name(STEP_CHOOSE, route.third_step)
        window.sidebar.set_step_count(route.step_count)
        window.backup_screen.set_for_new_iphone(route is Route.IPHONE_TO_IPHONE)

    window.connect_screen.route_changed.connect(on_route)

    def go_on_from_connect() -> None:
        screen = window.connect_screen
        if screen.route is Route.IPHONE_TO_ANDROID:
            go_to_backup()
            return
        if screen.route is Route.IPHONE_TO_IPHONE:
            old = screen.old_iphone()
            if old is None or not screen.snapshot.iphone_to_iphone_ready(screen.old_udid):
                return
            window.go_to(STEP_BACKUP)
            backup_flow.begin(old)
            return
        pair = screen.android_pair()
        if pair is None or not screen.snapshot.android_to_android_ready(screen.old_serial):
            return
        screen.continue_button.setEnabled(False)
        screen.footer_text.setText("Looking through the old phone…")
        android_start.start(*pair)

    def on_old_phone_read(session, new) -> None:
        window.connect_screen.continue_button.setEnabled(True)
        transfer_flow.begin(session, new)

    def on_old_phone_failed(item) -> None:
        window.connect_screen.continue_button.setEnabled(True)
        window.connect_screen.footer_text.setText(item.title)
        QMessageBox.warning(window, item.title, item.as_text())

    android_start.ready.connect(on_old_phone_read)
    android_start.failed.connect(on_old_phone_failed)
    window.connect_screen.continue_clicked.connect(go_on_from_connect)

    from phonebridge.services.device_info_service import DeviceInfoService
    from phonebridge.ui.toolkit.device_info import DeviceInfoFlow, DeviceInfoPanel

    toolkit = window.toolkit_screen
    info_panel = DeviceInfoPanel()
    toolkit.add_tool(info_panel, "Device info")
    from phonebridge.services.android_apps_service import AndroidAppsService

    android_apps = AndroidAppsService(adb_provider)
    shots_dir = (demo.root / "screenshots") if demo else Path.home() / "Pictures" / "PhoneBridge"
    open_path = lambda path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))  # noqa: E731
    info_flow = DeviceInfoFlow(
        info_panel, DeviceInfoService(info_backend, adb_provider),
        screenshot=lambda serial, label: android_apps.screenshot(serial, shots_dir, label),
        open_path=open_path)
    toolkit.phone_changed.connect(info_flow.show_phone)
    toolkit.refresh_clicked.connect(info_flow.refresh)

    from phonebridge.services.iphone_files_service import IPhoneFilesService
    from phonebridge.ui.toolkit.iphone_files import IPhoneFilesFlow, IPhoneFilesPanel

    files_panel = IPhoneFilesPanel()
    toolkit.add_tool(files_panel, "Files on iPhone", kinds=("iphone",))
    files_flow = IPhoneFilesFlow(
        files_panel, IPhoneFilesService(files_backend),
        choose_files=lambda: [Path(p) for p in QFileDialog.getOpenFileNames(
            window, "Choose files to add to the iPhone")[0]],
        choose_folder=choose_folder)
    toolkit.phone_changed.connect(files_flow.show_phone)
    toolkit.refresh_clicked.connect(files_flow.refresh)

    from phonebridge.services.android_files_service import AndroidFilesService
    from phonebridge.services.app_list_service import AppListService
    from phonebridge.ui.toolkit.android_files import AndroidFilesFlow, AndroidFilesPanel
    from phonebridge.ui.toolkit.apps import AppsFlow, AppsPanel

    android_files_panel = AndroidFilesPanel()
    toolkit.add_tool(android_files_panel, "Files on Android", kinds=("android",))
    android_files_flow = AndroidFilesFlow(
        android_files_panel, AndroidFilesService(adb_provider, work_dir),
        choose_files=lambda: [Path(p) for p in QFileDialog.getOpenFileNames(
            window, "Choose files to add to the phone")[0]],
        choose_folder=choose_folder)
    apps_panel = AppsPanel()
    toolkit.add_tool(apps_panel, "Apps")

    def choose_save_path(title: str) -> Path | None:
        chosen, _filter = QFileDialog.getSaveFileName(window, title, "apps.csv",
                                                      "CSV files (*.csv)")
        return Path(chosen) if chosen else None

    apps_flow = AppsFlow(
        apps_panel, AppListService(apps_backend, adb_provider), choose_save_path,
        android_apps=android_apps, choose_folder=choose_folder,
        choose_apks=lambda: [Path(p) for p in QFileDialog.getOpenFileNames(
            window, "Choose the app's APK file (all of them for a split app)", "",
            "Android apps (*.apk)")[0]],
        confirm=confirm)

    from phonebridge.backup.session import open_and_inventory
    from phonebridge.services.backups_service import apple_backup_roots
    from phonebridge.ui.toolkit.backups import BackupsFlow, BackupsPanel

    backups_panel = BackupsPanel()
    toolkit.add_tool(backups_panel, "Backups")
    backups_flow = BackupsFlow(
        backups_panel, adb_provider,
        roots=lambda: [work_dir / "backups", *apple_backup_roots()],
        open_backup=demo.open_backup if demo else open_and_inventory,
        ask_password=lambda error: ask_password(window, error),
        choose_folder=choose_folder)
    from phonebridge.paths import app_data_dir
    from phonebridge.services.bloatware_service import (
        RESTORE_FILE,
        BloatwareService,
        RestoreList,
    )
    from phonebridge.ui.toolkit.bloatware import BloatwareFlow, BloatwarePanel

    bloat_panel = BloatwarePanel()
    toolkit.add_tool(bloat_panel, "Preinstalled apps", kinds=("android",))
    restore_list = RestoreList.load((demo.root if demo else app_data_dir()) / RESTORE_FILE)
    bloat_flow = BloatwareFlow(bloat_panel, BloatwareService(adb_provider, restore_list),
                               confirm)
    from phonebridge.services.connection_doctor import ConnectionDoctor
    from phonebridge.services.health_check import HealthCheckService
    from phonebridge.services.logs_service import LogsService
    from phonebridge.services.recovery_helpers import RecoveryHelpers
    from phonebridge.ui.toolkit.troubleshoot import (
        DoctorFlow,
        DoctorPanel,
        TroubleshootFlow,
        TroubleshootPanel,
    )

    recovery = RecoveryHelpers(adb_provider, diagnostics_backend)
    trouble_panel = TroubleshootPanel()
    toolkit.add_tool(trouble_panel, "Troubleshoot")
    doctor_panel = DoctorPanel()
    toolkit.add_tool(doctor_panel, "Connection doctor", kinds=("iphone", "android", "none"))
    logs_root = (demo.root / "logs") if demo else Path.home() / "Documents" / "PhoneBridge logs"
    def choose_pdf(name: str) -> Path | None:
        chosen, _filter = QFileDialog.getSaveFileName(
            window, "Save the diagnostics report", str(Path.home() / "Documents" / name),
            "PDF files (*.pdf)")
        return Path(chosen) if chosen else None

    trouble_flow = TroubleshootFlow(
        trouble_panel, HealthCheckService(adb_provider, info_backend, diagnostics_backend),
        LogsService(adb_provider, diagnostics_backend, logs_root), recovery, confirm,
        open_path=open_path, choose_pdf=choose_pdf)
    from phonebridge.services.mirror_service import MirrorService
    from phonebridge.ui.toolkit.pc_cleanup import PcCleanupFlow, PcCleanupPanel
    from phonebridge.ui.toolkit.screen import ScreenFlow, ScreenPanel

    screen_panel = ScreenPanel()
    toolkit.add_tool(screen_panel, "Screen")
    mirror = MirrorService(adb_provider, tools_folder, screen_backend)
    screen_flow = ScreenFlow(screen_panel, mirror, open_path=open_path)
    cleanup_panel = PcCleanupPanel()
    toolkit.add_tool(cleanup_panel, "PC clean-up", kinds=("iphone", "android", "none"))

    def choose_vcf() -> Path | None:
        chosen, _filter = QFileDialog.getOpenFileName(window, "Choose a contacts file", "",
                                                      "Contacts (*.vcf)")
        return Path(chosen) if chosen else None

    cleanup_flow = PcCleanupFlow(cleanup_panel, choose_folder, choose_vcf, confirm)
    from phonebridge.services.android_advanced import AndroidAdvanced
    from phonebridge.transfer.media import ffmpeg_path

    advanced = AndroidAdvanced(adb_provider, ffmpeg=ffmpeg_path)
    doctor_flow = DoctorFlow(
        doctor_panel,
        ConnectionDoctor(adb_provider, diagnostics_backend,
                         lambda url: QDesktopServices.openUrl(QUrl(url))),
        recovery, adb_available=lambda: adb_provider() is not None,
        check_again=poller.poll_now, confirm=confirm,
        fastboot_restart=advanced.fastboot_restart)
    poller.snapshot.connect(doctor_flow.show_snapshot)
    from phonebridge.services.charging import ChargingService
    from phonebridge.services.hardware_checks import HardwareChecks
    from phonebridge.services.health_history import HealthHistory
    from phonebridge.services.panic_analyser import PanicAnalyser
    from phonebridge.ui.toolkit.diagnostics import DiagnosticsFlow, DiagnosticsPanel

    diag_panel = DiagnosticsPanel()
    toolkit.add_tool(diag_panel, "Diagnostics")

    def choose_save(name: str) -> Path | None:
        chosen, _filter = QFileDialog.getSaveFileName(
            window, "Save", str(Path.home() / "Documents" / name), "Text files (*.txt)")
        return Path(chosen) if chosen else None

    history_dir = (demo.root if demo else app_data_dir()) / "history"
    diag_flow = DiagnosticsFlow(
        diag_panel, PanicAnalyser(diagnostics_backend), diagnostics_backend,
        ChargingService(adb_provider, info_backend), HardwareChecks(adb_provider),
        DeviceInfoService(info_backend, adb_provider), HealthHistory(history_dir), confirm,
        choose_folder=choose_folder, choose_save=choose_save)
    from phonebridge.services.network_info import NetworkInfo
    from phonebridge.services.security_audit import SecurityAudit
    from phonebridge.ui.toolkit.security import (
        AndroidExtrasFlow,
        AndroidExtrasPanel,
        SecurityFlow,
        SecurityPanel,
    )

    security_panel = SecurityPanel()
    toolkit.add_tool(security_panel, "Security and network")
    security_flow = SecurityFlow(security_panel, SecurityAudit(adb_provider, info_backend),
                                 NetworkInfo(adb_provider, info_backend))
    extras_panel = AndroidExtrasPanel()
    toolkit.add_tool(extras_panel, "Android extras", kinds=("android",))
    extras_folder = (demo.root / "extras") if demo else Path.home() / "Documents" / \
        "PhoneBridge logs"
    extras_flow = AndroidExtrasFlow(extras_panel, advanced, extras_folder, confirm,
                                    open_path=open_path)
    tools = (info_flow, files_flow, android_files_flow, apps_flow, backups_flow, bloat_flow,
             trouble_flow, screen_flow, diag_flow, security_flow, extras_flow)
    for tool in tools[2:]:
        toolkit.phone_changed.connect(tool.show_phone)
        toolkit.refresh_clicked.connect(tool.refresh)
    if toolkit.phone is not None:
        for tool in tools:
            tool.show_phone(toolkit.phone)

    def can_close() -> bool:
        if (files_flow.busy or android_files_flow.busy or backups_flow.busy
                or bloat_flow.busy or trouble_flow.busy or doctor_flow.busy
                or cleanup_flow.busy or diag_flow.busy or security_flow.busy
                or extras_flow.busy) and not confirm(
                "Stop copying files and quit?",
                "Files already copied are safe. An unfinished file carries on next time."):
            return False
        if move_flow.busy:
            return confirm("Stop restoring and quit?",
                           "The new iPhone is still being restored. If you quit now, it goes "
                           "back to its setup screens and you can restore again later. "
                           "Nothing on the old iPhone or in the backup changes.")
        if not transfer_flow.busy:
            return True
        return confirm("Stop copying and quit?",
                       "PhoneBridge is still copying. If you quit now, everything copied so far "
                       "stays on the Android phone and you can carry on next time.")

    def shutdown() -> None:
        poller.shutdown()
        transfer_flow.close()
        move_flow.close()
        for tool in (*tools, doctor_flow, cleanup_flow):
            tool.wait()
        extras_flow.close()
        mirror.stop_all()
        backups_flow.close_backup()
        backup_flow.close()
        if demo is not None:
            demo.cleanup()

    window.can_close(can_close)
    window.on_close(shutdown)

    downloader: AdbDownloader | None = None

    def download_adb() -> None:
        nonlocal downloader
        if downloader is not None and downloader.isRunning():
            return
        answer = QMessageBox.question(
            window,
            "Download Android tools?",
            "PhoneBridge needs Google's free Android platform-tools (about 7 MB) to talk to "
            "your Android phone. They'll be downloaded directly from Google "
            "(dl.google.com) and kept in PhoneBridge's own folder.\n\nDownload them now?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            log.info("User declined the ADB download")
            return
        screen = window.connect_screen
        downloader = AdbDownloader()
        downloader.progress.connect(screen.set_download_progress)
        downloader.finished_ok.connect(lambda _path: (screen.hide_download_progress(), poller.poll_now()))
        downloader.failed.connect(
            lambda message: (
                screen.hide_download_progress(),
                QMessageBox.warning(window, "Download didn't finish", message),
            )
        )
        screen.set_download_progress(0, 0)
        downloader.start()

    window.connect_screen.download_adb.connect(download_adb)
    window.show()
    poller.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
