import argparse
import os

import torch

from autoencoder.deep_autoencoder import DeepAutoencoder
from util.linear_head_eval import linear_head_evaluation
from util.util_functions import get_best_device


def get_args_parser():
    parser = argparse.ArgumentParser('Set transformer detector', add_help=False)
    parser.add_argument('--seed', default=42, type=int)
    parser.add_argument('--checkpoint', required=True, help='Path to checkpoint')
    return parser


def main(checkpoint_path: str):
    device = get_best_device()
    model = DeepAutoencoder()
    model.to(device)
    state_dict = torch.load(checkpoint_path, map_location=device)

    new_state_dict = {}
    for k, v in state_dict.items():
        name = k[len('_orig_mod.'):] if k.startswith('_orig_mod.') else k  # remove `_orig_mod.`
        new_state_dict[name] = v

    model.load_state_dict(new_state_dict)
    model.eval()

    linear_head_evaluation(
        model.encoder,
        labeled_data_percentage=1.0,
        latent_dim=2048,
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser('Deep Autoencoder eval linear head', parents=[get_args_parser()])
    args = parser.parse_args()
    assert os.path.exists(args.checkpoint), f"Checkpoint {args.checkpoint} does not exist"
    main(args.checkpoint)
