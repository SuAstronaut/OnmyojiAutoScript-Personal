"""1280×720 引导图，来自用户提供的 20261130 分享包。只供起号使用。"""

from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr


def _anchor(name, rect, search, threshold=0.93):
    return RuleImage(
        rect, search, 'Template matching', threshold, f'./tasks/AccountStarter/story_res/{name}.png'
    )


def _text(name, roi, mode='Full'):
    return RuleOcr(roi=roi, area=roi, mode=mode, method='Default', keyword='', name=name)


LEVEL_BADGE = _text('starter_badge', (7, 20, 22, 24), 'Digit')
LEVEL_WIDE = _text('starter_level', (0, 23, 73, 18), 'Digit')
CATALOG = _anchor('catalog_current', (90, 15, 130, 40), (75, 5, 170, 60))
COURTYARD = _anchor('courtyard_tab_current', (135, 342, 96, 24), (105, 270, 150, 420))
SCENES = _anchor('scene_category_current', (135, 462, 96, 25), (105, 270, 150, 420))
INTERFACE = _anchor('interface_category_current', (135, 290, 96, 25), (105, 270, 150, 420))
APPLY = _anchor('res_flag_not_use', (999, 609, 110, 31), (729, 52, 470, 635), 0.8)
QUESTION = _anchor('click_dialogue_question_current', (790, 271, 24, 42), (0, 0, 1280, 720))
RIGHT_EDGE = _anchor('dialogue_question_right_edge', (1267, 235, 13, 32), (1256, 90, 24, 450))
LEFT_EDGE = _anchor('dialogue_ellipsis_left_edge', (3, 296, 23, 41), (0, 90, 40, 450))
SPEAKER = _anchor('xiaobai_dialogue_speaker', (339, 559, 67, 38), (325, 545, 95, 66))
LINE = _text('starter_xiaobai', (300, 606, 620, 46))

MOVIE_SKIP = _anchor('cinema_skip', (1186, 30, 60, 54), (1170, 15, 100, 90))
MOVIE_SEND = _anchor('cinema_send', (954, 660, 124, 45), (930, 640, 180, 80))
SUMMARY = _anchor('cinema_summary_title', (568, 220, 150, 47), (530, 195, 235, 95))
SUMMARY_OK = _anchor('cinema_summary_confirm', (688, 443, 176, 35), (650, 410, 250, 100))
SUMMARY_CANCEL = _anchor('cinema_summary_cancel', (419, 443, 176, 35), (380, 410, 260, 100))
AUDIO = _anchor('audio_download_title', (475, 200, 337, 49), (440, 180, 410, 90))
AUDIO_CANCEL = _anchor('audio_download_cancel', (422, 451, 125, 39), (390, 420, 190, 100))
AUDIO_OK = _anchor('audio_download_download', (726, 451, 132, 39), (690, 420, 210, 100))
DLC = _anchor('dlc_audio_title', (480, 204, 337, 37), (440, 184, 420, 80), 0.8)
EXIT_TITLE = _anchor('explore_exit_title', (532, 307, 208, 35), (520, 295, 235, 60))
EXIT_CANCEL = _anchor('explore_exit_cancel', (420, 380, 165, 51), (408, 368, 190, 75))
EXIT_OK = _anchor('explore_exit_confirm', (693, 380, 164, 51), (681, 368, 190, 75))
CART_START = _anchor('oboroguruma_long_press', (544, 652, 218, 49), (350, 610, 580, 110), 0.8)
CART_FIRST = _anchor('res_page_oboroguruma_2', (39, 608, 53, 54), (0, 581, 146, 139), 0.8)
CART_NEXT = _anchor('res_page_oboroguruma_3', (37, 608, 57, 55), (4, 582, 126, 127), 0.8)
CART_END = _anchor('res_page_oboroguruma_4', (80, 14, 143, 51), (4, 0, 255, 92), 0.8)

BASIC = _anchor('tutorial_basic_skill', (1004, 649, 49, 47), (990, 630, 80, 80))
INSTRUCTION = _text('starter_instruction', (815, 350, 385, 125))
GUARD = _anchor('tutorial_guard_skill', (1112, 650, 25, 28), (1093, 637, 70, 70))
HAND = _anchor('tutorial_guard_pointer', (1137, 679, 40, 41), (1125, 667, 65, 53))
FINGER = _anchor('tutorial_guard_pointer_core', (1146, 696, 14, 18), (1125, 667, 65, 53))
ALLY_TARGETS = tuple(
    _anchor(f'tutorial_ally_target_{i}', (462, 332, 38, 40), (20, 80, 1240, 450), 0.72) for i in range(6)
)
