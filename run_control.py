"""Cooperative pause at safe boundaries, without suspending native/GPU work."""


class RunControl:
    def __init__(self,stop,pause,paused,notify=lambda event:None):
        self.stop=stop;self.pause=pause;self.paused=paused;self.notify=notify

    def is_set(self):return self.stop.is_set()
    def set(self):self.stop.set()
    def wait(self,timeout=None):return self.stop.wait(timeout)

    def checkpoint(self):
        if self.stop.is_set():raise InterruptedError('Annulé')
        if not self.pause.is_set():return
        self.paused.set();self.notify('paused')
        try:
            while self.pause.is_set():
                if self.stop.wait(.1):raise InterruptedError('Annulé')
        finally:
            self.paused.clear()
        self.notify('resumed')
        if self.stop.is_set():raise InterruptedError('Annulé')


def checkpoint(stop):
    if hasattr(stop,'checkpoint'):stop.checkpoint()
    elif stop.is_set():raise InterruptedError('Annulé')
