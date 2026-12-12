"""Task-local random tap rectangles, retaining native input checks/pacing."""

from module.atom.click import RuleClick


def inset(rect):
    x, y, w, h = map(int, rect)
    if w < 2 or h < 2:
        raise ValueError('点击区域必须有非零随机范围')
    dx = min(6, max(0, w // 5))
    dy = min(6, max(0, h // 5))
    return x + dx, y + dy, max(2, w - 2 * dx), max(2, h - 2 * dy)


class RangedDevice:
    """Also covers reused Plotline/child-task direct coordinate taps.

    Known RuleClick rectangles are preserved. Legacy coordinate-only clicks
    use a small screen-bounded 5x5 range; no global Device method is modified.
    """

    def __init__(self, device):
        object.__setattr__(self, '_wrapped', device)

    def __getattr__(self, key):
        return getattr(self._wrapped, key)

    def __setattr__(self, key, value):
        setattr(self._wrapped, key, value)

    def click(
        self, x, y, control_check=True, control_name='Click', pace=True, control_roi=None, repeat_exempt=False
    ):
        if control_roi is None:
            left = max(0, min(1275, int(x) - 2))
            top = max(0, min(715, int(y) - 2))
            control_roi = (left, top, 5, 5)
        left, top, w, h = map(int, control_roi)
        if w < 2 or h < 2 or left < 0 or top < 0 or left + w > 1280 or top + h > 720:
            raise ValueError('一键起号点击范围无效，停止输入')
        target = RuleClick(control_roi, control_roi, name=control_name)
        px, py = target.coord()
        if not (left <= px < left + w and top <= py < top + h):
            raise ValueError('随机点击落点超出确认范围，停止输入')
        return self._wrapped.click(
            px,
            py,
            control_check=control_check,
            control_name=control_name,
            pace=pace,
            control_roi=control_roi,
            repeat_exempt=repeat_exempt,
        )
