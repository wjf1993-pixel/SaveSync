# -*- mode: python ; coding: utf-8 -*-
import os

# 排除不需要的 PySide6 模块
qt_excludes = [
    'PySide6.QtQuick',
    'PySide6.QtQuick3D',
    'PySide6.QtQuickControls2',
    'PySide6.QtQuickWidgets',
    'PySide6.QtQml',
    'PySide6.QtQmlMeta',
    'PySide6.QtQmlModels',
    'PySide6.QtQmlWorkerScript',
    'PySide6.QtPdf',
    'PySide6.QtPdfWidgets',
    'PySide6.QtNetwork',
    'PySide6.QtOpenGL',
    'PySide6.QtOpenGLWidgets',
    'PySide6.QtSvg',
    'PySide6.QtSvgWidgets',
    'PySide6.QtVirtualKeyboard',
    'PySide6.QtTest',
    'PySide6.QtSql',
    'PySide6.QtMultimedia',
    'PySide6.QtMultimediaWidgets',
    'PySide6.QtBluetooth',
    'PySide6.QtPositioning',
    'PySide6.QtSensors',
    'PySide6.QtSerialBus',
    'PySide6.QtSerialPort',
    'PySide6.QtSpatialAudio',
    'PySide6.QtWebChannel',
    'PySide6.QtWebSockets',
    'PySide6.QtXml',
    'PySide6.QtRemoteObjects',
    'PySide6.QtScxml',
    'PySide6.QtTextToSpeech',
    'PySide6.QtUiTools',
    'PySide6.QtDesigner',
    'PySide6.QtHelp',
    'PySide6.QtCharts',
    'PySide6.QtDataVisualization',
    'PySide6.QtGraphs',
    'PySide6.QtGraphsWidgets',
    'PySide6.Qt3DAnimation',
    'PySide6.Qt3DCore',
    'PySide6.Qt3DExtras',
    'PySide6.Qt3DInput',
    'PySide6.Qt3DLogic',
    'PySide6.Qt3DRender',
    'PySide6.QtAxContainer',
    'PySide6.QtDBus',
    'PySide6.QtHttpServer',
    'PySide6.QtLocation',
    'PySide6.QtNetworkAuth',
    'PySide6.QtNfc',
    'PySide6.QtWebEngineCore',
    'PySide6.QtWebEngineQuick',
    'PySide6.QtWebEngineWidgets',
]

a = Analysis(
    ['main.py'],
    pathex=['src'],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=qt_excludes,
    noarchive=False,
    optimize=0,
)

# 需要过滤剔除的冗余二进制文件 (软件光栅化 OpenGL、未使用的 Qt 动态库与插件)
unwanted_binaries = {
    'opengl32sw.dll',
    'qt6quick.dll',
    'qt6qml.dll',
    'qt6qmlmeta.dll',
    'qt6qmlmodels.dll',
    'qt6qmlworkerscript.dll',
    'qt6pdf.dll',
    'qt6opengl.dll',
    'qt6network.dll',
    'qt6svg.dll',
    'qt6virtualkeyboard.dll',
    'qtnetwork.pyd',
    'd3dcompiler_47.dll',
}

unwanted_plugin_dirs = {
    'tls',
    'networkinformation',
    'platforminputcontexts',
    'generic',
}

filtered_binaries = []
for b in a.binaries:
    name = os.path.basename(b[0]).lower()
    dest = b[1].lower().replace('\\', '/')
    if name in unwanted_binaries:
        continue
    # 过滤不必要的插件目录
    parts = dest.split('/')
    if 'plugins' in parts:
        idx = parts.index('plugins')
        if idx + 1 < len(parts) and parts[idx + 1] in unwanted_plugin_dirs:
            continue
    filtered_binaries.append(b)
a.binaries = filtered_binaries

# 过滤翻译文件：只保留简体中文翻译，剔除其余几十种语言包 (约 6MB+)
filtered_datas = []
for d in a.datas:
    dest = d[0].lower().replace('\\', '/')
    if 'translations' in dest:
        if not (dest.endswith('zh_cn.qm') or dest.endswith('zh_hans.qm')):
            continue
    filtered_datas.append(d)
a.datas = filtered_datas

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SaveSync',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/app.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='SaveSync',
)
