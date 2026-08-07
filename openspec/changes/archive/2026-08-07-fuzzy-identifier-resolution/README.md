# fuzzy-identifier-resolution

Customization 5 of the BM fork: when an exact permalink/title match fails, conservatively resolve a short identifier to the single entity whose permalink ends with /<short> or whose title matches. Ambiguous -> list candidates + warn, no mutate. Never silently edit the wrong entity.
