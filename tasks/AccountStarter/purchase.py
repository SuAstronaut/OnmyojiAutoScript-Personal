"""Explicit starter shop choices. Missing or invalid settings cannot select a pack."""

PACKS = {
    'newbie_498': {'title': '超值体力礼盒', 'aliases': ('超值体力礼盒',), 'price': 498, 'tab': '新手'},
    'oni_30': {'title': '限定鬼王礼', 'aliases': ('限定鬼王礼', '鬼王限定礼'), 'price': 30, 'tab': '特殊'},
}


def spec(choice):
    return PACKS[getattr(choice, 'value', choice)]


def affordable(choice, jade):
    key = getattr(choice, 'value', choice)
    if type(jade) is not int or not isinstance(key, str) or key not in PACKS:
        return False
    price = PACKS[key]['price']
    # The one-off offer requires a positive balance after purchase.
    return jade > price if key == 'newbie_498' else jade >= price
