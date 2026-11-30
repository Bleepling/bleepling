from concurrent.futures import Future
from threading import Thread


def run_background(widget, work, finished):
    """Run work off Tk's thread. Deliver the completed Future on the UI thread."""
    result = Future()

    def worker():
        try:
            result.set_result(work())
        except Exception as exc:
            result.set_exception(exc)

    def poll():
        if result.done():
            finished(result)
        else:
            widget.after(100, poll)

    Thread(target=worker, daemon=True).start()
    widget.after(100, poll)
