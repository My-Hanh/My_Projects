from sklearn.metrics import confusion_matrix
import numpy as np

import torch
import torchvision.transforms.v2 as transforms
from datasets import load_dataset
from model import NeuralNetwork
from torch import nn
from torch.utils.data import DataLoader
from torch.utils.tensorboard.writer import SummaryWriter

# ---------------------------------------------------------------------------------
# hyperparameters
# ---------------------------------------------------------------------------------
LEARNING_RATE = 0.001
BATCH_SIZE = 32
EPOCHS = 5
IMG_SIZE = (128, 128)
SEED = 42

# helper vars
MODEL_OUT = "model.pth"
DEVICE = (
    "cuda"
    if torch.cuda.is_available()
    else "mps"
    if torch.backends.mps.is_available()
    else "cpu"
)


# ---------------------------------------------------------------------------------
# helper functions
# ---------------------------------------------------------------------------------
@torch.inference_mode()
def evaluate(writer, step, dataloader, model, loss_fn):
    num_samples = len(dataloader.dataset)
    num_batches = len(dataloader)
    test_loss, correct = 0, 0
    model.eval()
    for batch in dataloader:
        input, output = batch["img"].to(DEVICE), batch["class"].to(DEVICE)

        pred = model(input)
        test_loss += loss_fn(pred, output).item()
        correct += (pred.argmax(1) == output).type(torch.float).sum().item()

    # compute metrics
    test_loss /= num_batches
    correct /= num_samples

    # logging
    writer.add_scalar("Loss/Test", test_loss, step)
    writer.add_scalar("Accuracy/Test", correct, step)
    print(
        f"Test Error: \n Accuracy: {(100*correct):>0.1f}%, Avg loss: {test_loss:>8f} \n"
    )

    # Print accuracy & avergage loss
    print(f"Accuracy: {correct:.4f}")
    print(f"Average Loss: {test_loss:.4f}")


def train_one_epoch(writer, step, dataloader, model, loss_fn, optimizer):
    num_samples = len(dataloader.dataset)
    num_batches = len(dataloader)
    train_loss, correct = 0, 0
    model.train()
    for idx, batch in enumerate(dataloader):
        input, output = batch["img"].to(DEVICE), batch["class"].to(DEVICE)

        # forward
        pred = model(input)
        loss = loss_fn(pred, output)
        train_loss += loss.item()
        correct += (pred.argmax(1) == output).type(torch.float).sum().item()

        # backward
        loss.backward()
        optimizer.step()
        optimizer.zero_grad()

        loss, current = loss.item(), (idx + 1) * len(input)
        print(f"loss: {loss:>7f}  [{current:>5d}/{num_samples:>5d}]")

    # compute metrics
    train_loss /= num_batches
    correct /= num_samples

    # logging
    writer.add_scalar("Loss/Train", train_loss, step)
    writer.add_scalar("Accuracy/Train", correct, step)
    print(
        f"Train Error: \n Accuracy: {(100*correct):>0.1f}%, Avg loss: {train_loss:>8f} \n"
    )

def count_parameters(model):
    return sum(p.numel() for p in model.parameters() if p.requires_grad)

def main():
    # -----------------------------------------------------------------------------
    # data
    # -----------------------------------------------------------------------------
    transform_img = transforms.Compose(
        [
            transforms.PILToTensor(),
            transforms.Resize(IMG_SIZE, antialias=True),
            transforms.ToDtype(torch.float32, scale=True),
        ]
    )

    def transform(samples):
        samples["img"] = [transform_img(img) for img in samples["img"]]
        samples["class"] = [torch.tensor(c) for c in samples["class"]]
        return samples

    # load dataset & apply transform
    ds = load_dataset("cvdl/oxford-pets")
    ds = ds.select_columns(["img", "class"])
    ds = ds.with_transform(transform)

    # Create data loaders.
    data_loader_train = DataLoader(
        ds["train"],
        batch_size=BATCH_SIZE,
    )
    data_loader_valid = DataLoader(
        ds["valid"],
        batch_size=1,
    )

    # ---------------------------------------------------------------------------------
    # model & optimizer
    # ---------------------------------------------------------------------------------
    model = NeuralNetwork().to(DEVICE)
    loss_fn = nn.CrossEntropyLoss()
    optimizer = torch.optim.SGD(model.parameters(), lr=LEARNING_RATE)

    # ---------------------------------------------------------------------------------
    # logging
    # ---------------------------------------------------------------------------------
    writer = SummaryWriter()

    # ---------------------------------------------------------------------------------
    # training
    # ---------------------------------------------------------------------------------
    for t in range(EPOCHS):
        print(f"Epoch {t+1}\n-------------------------------")
        train_one_epoch(writer, t + 1, data_loader_train, model, loss_fn, optimizer)
        evaluate(writer, t + 1, data_loader_valid, model, loss_fn)
    writer.close()
    print("Done!")

    # -------------------------------------------------
    # Feature Map Visualization
    # -------------------------------------------------
    # import matplotlib.pyplot as plt

    # model.eval()

    # # take one image from validation set
    # batch = next(iter(data_loader_valid))
    # image = batch["img"].to(DEVICE)

    # with torch.inference_mode():
    #     _ = model(image)

    # # retrieve feature maps
    # fm1 = model.feature_maps["conv1"][0]
    # fm2 = model.feature_maps["conv2"][0]

    # # visualize first convolution layer maps
    # fig, axes = plt.subplots(1, 6, figsize=(12,4))
    # for i in range(6):
    #     axes[i].imshow(fm1[i].cpu(), cmap="gray")
    #     axes[i].axis("off")
    # plt.suptitle("Feature Maps - Conv Layer 1")
    # plt.show()

    # # visualize second convolution layer maps
    # fig, axes = plt.subplots(1, 6, figsize=(12,4))
    # for i in range(6):
    #     axes[i].imshow(fm2[i].cpu(), cmap="gray")
    #     axes[i].axis("off")
    # plt.suptitle("Feature Maps - Conv Layer 2")
    # plt.show()

    # ---------------------------
    # Print number of parameters
    # ---------------------------
    print("Trainable parameters:", count_parameters(model))

    # ---------------------------
    # Confusion Matrix
    # ---------------------------
    # Collect predictions and labels for confusion matrix
    all_preds = []
    all_labels = []
    
    model.eval()

    for batch in data_loader_valid:
        input, output = batch["img"].to(DEVICE), batch["class"].to(DEVICE)

        pred = model(input)
        preds = pred.argmax(1)

        all_preds.extend(preds.cpu().numpy())
        all_labels.extend(output.cpu().numpy())

    # Compute confusion matrix
    cm = confusion_matrix(all_labels, all_preds, labels=list(range(37)))
    print("Confusion Matrix:")
    print(cm)

    # ---------------------------------------------------------------------------------
    # save model
    # ---------------------------------------------------------------------------------
    torch.save(model.state_dict(), MODEL_OUT)
    print(f"Saved PyTorch Model State to {MODEL_OUT}")


if __name__ == "__main__":
    torch.manual_seed(SEED)
    main()

    