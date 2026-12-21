import torch
import torchvision
from torch import nn


def get_best_device() -> torch.device:
    if torch.cuda.is_available():
        return torch.device('cuda')
    if torch.mps.is_available():
        return torch.device('mps')
    return torch.device('cpu')


def create_resnet50_encoder():
    resnet50 = torchvision.models.resnet50()
    resnet50 = nn.Sequential(
        *(list(resnet50.children())[:-1]) +  # Remove the last layer (classifier)
         [nn.Flatten()]  # Flatten 2048x1x1 to 2048
    )
    return resnet50


def create_resnet18_encoder():
    resnet18 = torchvision.models.resnet18()
    resnet18 = nn.Sequential(
        *(list(resnet18.children())[:-1]) +  # Remove the last layer (classifier)
         [nn.Flatten()]  # Flatten 2048x1x1 to 2048
    )
    return resnet18

def create_resnet50_decoder():
    # Define the decoder blocks with skip connections
    class DecoderBlock(nn.Module):
        def __init__(self, in_channels, out_channels, stride=2, padding=1, output_padding=1):
            super().__init__()
            self.upsample = nn.ConvTranspose2d(
                in_channels, out_channels, kernel_size=3, stride=stride, padding=padding, output_padding=output_padding
            )
            self.bn = nn.BatchNorm2d(out_channels)
            self.relu = nn.ReLU()

        def forward(self, x, skip_x=None):
            x = self.upsample(x)
            x = self.bn(x)
            if skip_x is not None:
                x = x + skip_x  # Add the skip connection
            x = self.relu(x)
            return x

    # Create the decoder
    decoder = nn.Sequential(
        nn.Unflatten(1, (2048, 1, 1)),  # 256 -> 1x1x256
        DecoderBlock(2048, 1024, stride=1, padding=0, output_padding=0),  # 1x1 -> 3x3
        DecoderBlock(1024, 512),  # 3x3 -> 6x6
        DecoderBlock(512, 256),  # 6x6 -> 12x12
        DecoderBlock(256, 128),  # 12x12 -> 24x24
        DecoderBlock(128, 64),  # 24x24 -> 48x48
        nn.ConvTranspose2d(64, 3, kernel_size=5, stride=2, padding=2, output_padding=1),  # 48x48 -> 96x96
        nn.Tanh()
    )
    return decoder
