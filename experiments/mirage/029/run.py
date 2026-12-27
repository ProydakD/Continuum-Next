"""Ищем лучший код, а не только первую нумерацию карточек."""
import json
from itertools import combinations, permutations, product

orders = list(permutations("ABC"))
alphabet = list(product((False, True), orders))


def swaps(order):
    a, b, c = order
    return (b, a, c), (a, c, b)


def silent(book):
    return sum((bit, changed) in book for bit, order in book for changed in swaps(order))


books = list(combinations(alphabet, 8))
minimum = min(silent(book) for book in books)
largest_safe = max(n for n in range(1, 9)
                   if any(not silent(book) for book in combinations(alphabet, n)))
control = 0
for decisions in product((False, True), repeat=3):
    labelled = tuple(zip("ABC", decisions))
    for received in swaps(labelled):
        control += dict(received) != dict(labelled)

print(json.dumps(dict(codebooks=len(books), perturbations_per_book=16,
                      best_silent=minimum, safe_capacity=largest_safe,
                      labelled_silent=control)))
