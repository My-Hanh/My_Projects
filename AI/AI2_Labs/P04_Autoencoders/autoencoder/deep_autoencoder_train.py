from datetime import datetime

import torch
import torch.nn as nn
import torch.optim as optim
import torchmetrics
import os

import torchvision

from autoencoder.deep_autoencoder import DeepAutoencoder
from util.util_functions import get_best_device
from util.dataset import get_unsupervised_train_loader, get_val_loader
from tqdm import tqdm


def mytqdm(data_loader, batch_size: int):
    return tqdm(data_loader, total=len(data_loader)*batch_size, unit='samples', unit_divisor=1000/batch_size)


def train(output_path_run: str):

    def write_img_img_hat(img, img_hat, name: str):
        img_hat = img_hat.detach().cpu()
        img = img.detach().cpu()
        paired_rows = []
        for i in range(img.shape[0]):
            paired_rows.append(img[i].unsqueeze(0))
            paired_rows.append(img_hat[i].unsqueeze(0))
        combined = torchvision.utils.make_grid(torch.cat(paired_rows), nrow=2)
        torchvision.utils.save_image(combined, os.path.join(output_path_run, name))

    NUM_EPOCHS = 50
    BATCH_SIZE = 64

    train_loader = get_unsupervised_train_loader(batch_size=BATCH_SIZE)
    val_loader = get_val_loader(batch_size=BATCH_SIZE)
    val_data_batch = next(iter(val_loader))

    model = DeepAutoencoder()

    criterion = nn.MSELoss()
    optimizer = optim.Adam(model.parameters(), lr=0.001)

    device = get_best_device()
    print(f'Using device: {device}')

    model.to(device)
    model = torch.compile(model)

    train_loss_metric = torchmetrics.MeanMetric().to(device)
    print('Start Training')
    for epoch in range(NUM_EPOCHS):
        train_loss_metric.reset()

        model.train()
        for data in (pbar := mytqdm(train_loader, BATCH_SIZE)):
            img, _ = data
            img = img.to(device)

            img_hat = model(img)
            loss = criterion(img_hat, img)

            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            train_loss_metric.update(loss)

            pbar.n += BATCH_SIZE
            pbar.set_postfix_str(f'Loss: {loss.item():.4f}')
            pbar.set_description(f'Epoch [{epoch + 1}/{NUM_EPOCHS}], Loss: {loss.item():.4f}')

            if pbar.n > len(train_loader)*BATCH_SIZE - BATCH_SIZE:
                write_img_img_hat(img, img_hat, name=f'epoch_{epoch + 1}_train_reconstruction.png')

        print(f'Epoch [{epoch + 1}/{NUM_EPOCHS}], (Avg) Loss: {train_loss_metric.compute():.4f}')

        with torch.no_grad():
            model.eval()
            img, _ = val_data_batch
            img = img.to(device)
            img_hat = model(img)
            write_img_img_hat(img, img_hat, name=f'epoch_{epoch + 1}_val_reconstruction.png')

    print('Finished Training')

    checkpoint_path = os.path.join(output_path_run, 'deep_autoencoder.pth')
    torch.save(model.state_dict(), checkpoint_path)


if __name__ == '__main__':
    output_path = os.getenv("OUTPUT_PATH")
    assert output_path is not None, "Please set the environment variable OUTPUT_PATH to the path of the output directory."

    output_path_run = os.path.join(output_path, datetime.now().strftime("%Y%m%d_%H%M%S"))
    print(f"Saving output to {output_path_run}")
    os.makedirs(output_path_run, exist_ok=True)
    train(output_path_run)
