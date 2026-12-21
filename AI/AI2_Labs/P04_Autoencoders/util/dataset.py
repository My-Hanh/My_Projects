import os
import random

import torchvision
from util.STL10 import STL10
import torchvision.transforms as transforms
from torch.utils.data import DataLoader, SubsetRandomSampler, Dataset


def get_stl10_path() -> str:
    current_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(current_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    return data_dir


def get_supervised_train_loader(labeled_data_percentage=1.0, batch_size=64) -> DataLoader:
    transform = transforms.Compose([
        transforms.ToTensor(),
        transforms.Normalize((0.5, 0.5, 0.5), (0.5, 0.5, 0.5))
    ])
    train_dataset = STL10(root=get_stl10_path(), split='train', transform=transform, download=False)
    print("Supervised Train Set Size (Labeled)", len(train_dataset))

    num_labeled_samples = int(len(train_dataset) * labeled_data_percentage)

    indices = list(range(len(train_dataset)))
    random.seed(42)  # Set a seed for reproducibility
    random.shuffle(indices)

    labeled_indices = indices[:num_labeled_samples]

    sampler = SubsetRandomSampler(labeled_indices)

    return DataLoader(train_dataset, batch_size=batch_size, sampler=sampler)


class TransformedDataset(Dataset):
    def __init__(self, dataset, transform):
        self.dataset = dataset
        self.transform = transform

    def __len__(self):
        return len(self.dataset)

    def __getitem__(self, idx):
        image, label = self.dataset[idx]
        return self.transform(image), label


def get_unsupervised_train_loader(batch_size=64, train_transform=None) -> DataLoader:
    assert False, "This should not run in this exercise"
    transform = transforms.Compose([
        # transforms.ToTensor(),
        # transforms.Normalize((0.5, 0.5, 0.5), (0.5, 0.5, 0.5)),
    ])
    dataset = STL10(root=get_stl10_path(), split='train+unlabeled', transform=transform, download=True)
    print("Unsupervised Train Set Size (Unlabeled)", len(dataset))

    if train_transform is not None:
        dataset = TransformedDataset(dataset, train_transform)

    return DataLoader(dataset, batch_size=batch_size, shuffle=True)


def get_val_loader(batch_size=64) -> DataLoader:
    """
    Returns a DataLoader for the STL-10 test set.
    """
    transform = transforms.Compose([
        transforms.ToTensor(),
        transforms.Normalize((0.5, 0.5, 0.5), (0.5, 0.5, 0.5))
    ])
    test_dataset = STL10(root=get_stl10_path(), split='test', transform=transform, download=False)
    print("Test Set Size", len(test_dataset))

    return DataLoader(test_dataset, batch_size=batch_size, shuffle=False)