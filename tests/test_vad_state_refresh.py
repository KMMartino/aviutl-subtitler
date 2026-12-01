import unittest

import torch

from subtitler.vad import _speech_probabilities


class VadStateRefreshTests(unittest.TestCase):
    def test_refresh_preserves_each_frame_once_and_global_progress(self):
        class Model:
            def __init__(self):
                self.starts = []
                self.resets = []

            def reset_states(self):
                self.resets.append(len(self.starts))

            def __call__(self, chunk, rate):
                self.starts.append(float(chunk[0]))
                return torch.tensor(.9)

        rate = 16000
        samples = torch.arange(65 * rate, dtype=torch.float32)
        model = Model()
        progress = []
        probabilities, stride = _speech_probabilities(samples, model, rate, progress.append)
        self.assertEqual(model.starts, list(range(0, len(samples), stride)))
        self.assertEqual(model.resets, [0, 938, 1875])
        self.assertEqual(len(probabilities), len(model.starts))
        self.assertEqual(progress[-1], 100.)
        self.assertEqual(progress, sorted(progress))


if __name__ == '__main__':
    unittest.main()
