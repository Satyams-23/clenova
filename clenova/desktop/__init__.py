"""Clenova desktop app: a native window (pywebview + WebView2) showing a React UI.

  React UI  --window.pywebview.api.xxx()-->  Api (this package)  -->  clenova.core
  React UI  <--window.clenovaEvent({...})--  background threads push live progress
"""
