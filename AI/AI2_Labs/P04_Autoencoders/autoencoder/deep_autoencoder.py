import torch.nn as nn

from util.util_functions import create_resnet50_encoder, create_resnet50_decoder


def create_encoder():
    def cnnBlock(in_channels, out_channels, kernel_size, act: nn.Module = nn.GELU()):
        return (
            nn.Conv2d(in_channels, out_channels, kernel_size=kernel_size, stride=1, padding=1),
            act,
            nn.MaxPool2d(2),
        )

    return nn.Sequential(
        *cnnBlock(3, 32, kernel_size=3),  # 96x96 -> 48x48
        *cnnBlock(32, 64, kernel_size=3),  # 48x48 -> 24x24
        *cnnBlock(64, 128, kernel_size=3),  # 24x24 -> 12x12
        *cnnBlock(128, 256, kernel_size=3),  # 12x12 -> 6x6
        *cnnBlock(256, 512, kernel_size=3, act=nn.Identity()),  # 6x6 -> 3x3
        nn.AvgPool2d(kernel_size=3),  # 3x3 -> 1x1
        nn.Flatten(),  # 1x1 -> 512
        nn.Tanh()
    )


class DeepAutoencoder(nn.Module):
    def __init__(self):
        super(DeepAutoencoder, self).__init__()
        self.encoder = create_resnet50_encoder()
        self.decoder = create_resnet50_decoder()

    def forward(self, x):
        x = self.encoder(x)
        x = self.decoder(x)
        return x
