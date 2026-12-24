import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import figstyle as fs


def test_whole_markers():
    fig, ax = plt.subplots()
    edge = ax.plot([0, 50, 100], [1, 2, 3], "o")[0]
    out = ax.plot([150], [2], "o")[0]
    curve = ax.plot([0, 100], [0, 4])[0]
    dots = ax.scatter([0, 100], [0, 4])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 4)
    fs.whole_markers(fig)
    assert not edge.get_clip_on() and not dots.get_clip_on()
    assert out.get_clip_on() and curve.get_clip_on()
    plt.close(fig)
