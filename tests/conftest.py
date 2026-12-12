import os

# Force Qt's headless platform so widget tests run without a display.
# Must be set before PySide6 is imported anywhere in the test session.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")