from math import asin, cos, radians, sin, sqrt


def distance_m(latitude, longitude, other_latitude, other_longitude):
    first, second = radians(latitude), radians(other_latitude)
    delta_longitude = radians(other_longitude - longitude)
    square = sin((second - first) / 2) ** 2 + cos(first) * cos(second) * sin(delta_longitude / 2) ** 2
    return round(12_742_000 * asin(sqrt(min(1, square))))
