import unittest

from bleepling.services.subtitle_credits import clean_credit_segments, clean_credit_words


def words(sentence, step):
    return [dict(word=text, start=i * step, end=(i + 1) * step)
            for i, text in enumerate(sentence.split())]


class SubtitleCredits(unittest.TestCase):
    def test_repeated_credits_in_resumed_blocks(self):
        source = words("Anfang Untertitelung des ZDF für funk, 2017 © ZDF, 2020 Ende", 4)
        self.assertEqual(clean_credit_words(source), [source[0], source[-1]])

    def test_genuine_speech_and_normal_speed_quotation(self):
        for sentence in ("Das ZDF berichtet.", "Untertitelung des ZDF für funk, 2017"):
            source = words(sentence, .4)
            self.assertEqual(clean_credit_words(source, whole_segment=True), source)

    def test_stretched_credit_isolated_in_segment(self):
        source = words("Untertitelung des ZDF 2017", 5)
        self.assertEqual(clean_credit_segments([dict(words=source)]), [])
