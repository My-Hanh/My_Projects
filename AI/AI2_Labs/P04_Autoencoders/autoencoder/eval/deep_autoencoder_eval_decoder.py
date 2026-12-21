import torch
import torchvision

from autoencoder.deep_autoencoder import DeepAutoencoder
from util.util_functions import get_best_device
from util.dataset import get_unsupervised_train_loader


def eval():
    train_loader = get_unsupervised_train_loader()
    device = get_best_device()

    # Example of loading the model
    model = DeepAutoencoder()
    model.to(device)
    model.load_state_dict(torch.load('deep_autoencoder.pth'))
    model.eval()

    import matplotlib.pyplot as plt

    # Get a batch of test images
    dataiter = iter(train_loader)
    images, labels = next(dataiter)

    # Reconstruct images
    images = images.to(device)
    reconstructed_images = model(images)
    images = images.cpu()
    reconstructed_images = reconstructed_images.cpu()

    # Display original and reconstructed images
    n = 5  # Number of images to display
    plt.figure(figsize=(20, 4))
    for i in range(n):
        # Original images
        ax = plt.subplot(2, n, i + 1)
        plt.imshow(torchvision.utils.make_grid(images[i].unsqueeze(0)).permute(1,2,0).clamp(-1,1)*0.5 + 0.5) # De-normalize and display
        ax.get_xaxis().set_visible(False)
        ax.get_yaxis().set_visible(False)

        # Reconstructed images
        ax = plt.subplot(2, n, i + 1 + n)
        plt.imshow(torchvision.utils.make_grid(reconstructed_images[i].unsqueeze(0).detach()).permute(1,2,0).clamp(-1,1)*0.5 + 0.5) # De-normalize and display
        ax.get_xaxis().set_visible(False)
        ax.get_yaxis().set_visible(False)
    plt.show()


if __name__ == '__main__':
    eval()