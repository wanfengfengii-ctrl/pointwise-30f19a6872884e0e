def positive(value):
    if type(value) is not int or value < 1:
        raise ValueError('expected positive integer')
    return value


def version(pair):
    site, serial = pair
    return positive(site), positive(serial)


def point_number(value):
    if type(value) is not int or value < 0:
        raise ValueError('invalid survey point')
    return value
