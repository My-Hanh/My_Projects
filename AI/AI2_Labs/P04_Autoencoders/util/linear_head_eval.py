import torch
import torch.nn as nn
import torch.optim as optim
from tqdm import tqdm

from util.dataset import get_supervised_train_loader, get_val_loader
from util.util_functions import get_best_device


def linear_head_evaluation(encoder=None, labeled_data_percentage=0.1, num_epochs=25, learning_rate=0.001, batch_size=64, latent_dim=512) -> float:
    device = get_best_device()

    if encoder is not None:
        encoder.to(device)
        encoder.eval()
        # Freeze the encoder weights
        for param in encoder.parameters():
            param.requires_grad = False

    # Create the linear head
    num_classes = 10  # ImageNette has 10 classes
    linear_head = nn.Linear(latent_dim, num_classes).to(device)  # 64 is the output channels of the encoder

    train_loader = get_supervised_train_loader(labeled_data_percentage=labeled_data_percentage, batch_size=batch_size)
    val_loader = get_val_loader(batch_size=batch_size)

    criterion = nn.CrossEntropyLoss()
    optimizer = optim.Adam(linear_head.parameters(), lr=learning_rate)

    best_val_accuracy = 0.0

    for epoch in range(num_epochs):
        linear_head.train()
        train_loss = 0.0
        train_correct = 0
        train_total = 0

        # Train the linear head
        for images, labels in tqdm(train_loader, desc=f"Epoch {epoch + 1}/{num_epochs} - Training"):
            images, labels = images.to(device), labels.to(device)
            if encoder is not None:
                with torch.no_grad():
                    features = encoder(images)
            else:
                features = images.view(images.size(0), -1)
            outputs = linear_head(features)
            loss = criterion(outputs, labels)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            train_loss += loss.item()
            _, predicted = torch.max(outputs.data, 1)
            train_total += labels.size(0)
            train_correct += (predicted == labels).sum().item()

        train_accuracy = 100 * train_correct / train_total
        print(f"Epoch {epoch + 1}/{num_epochs}, Train Loss: {train_loss / len(train_loader):.4f}, Train Accuracy: {train_accuracy:.2f}%")

        # Evaluate the linear head
        linear_head.eval()
        val_loss = 0.0
        val_correct = 0
        val_total = 0
        with torch.no_grad():
            for images, labels in tqdm(val_loader, desc=f"Epoch {epoch + 1}/{num_epochs} - Validation"):
                images, labels = images.to(device), labels.to(device)
                if encoder is not None:
                    features = encoder(images)
                else:
                    features = images.view(images.size(0), -1)
                outputs = linear_head(features)
                loss = criterion(outputs, labels)
                val_loss += loss.item()
                _, predicted = torch.max(outputs.data, 1)
                val_total += labels.size(0)
                val_correct += (predicted == labels).sum().item()

        val_accuracy = 100 * val_correct / val_total
        best_val_accuracy = max(best_val_accuracy, val_accuracy)
        print(f"Epoch {epoch + 1}/{num_epochs}, Val Loss: {val_loss / len(val_loader):.4f}, Val Accuracy: {val_accuracy:.2f}%")

    if encoder is not None:
        encoder.to(device)
        encoder.train()
        # Unfreeze the encoder weights
        for param in encoder.parameters():
            param.requires_grad = True

    print(f"Best Validation Accuracy: {best_val_accuracy:.2f}%")
    return best_val_accuracy


if __name__ == '__main__':
    import torch
    from torch import nn
    from util.util_functions import get_best_device

    device = get_best_device()
    random_encoder = nn.Sequential(
        nn.Flatten(),
        nn.Linear(96*96*3, 256),  # random projection
    )
    random_encoder.to(device)
    random_encoder.eval()

    linear_head_evaluation(
        random_encoder,
        labeled_data_percentage=1.0,
    )
