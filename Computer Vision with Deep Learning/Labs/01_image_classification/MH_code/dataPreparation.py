from datasets import load_dataset
import torchvision.transforms.v2 as transforms
import torch
from torch.utils.data import DataLoader

IMG_SIZE = None

# Image Tranformation
def transform(samples):
    

    transform_img = transforms.Compose([
        transforms.PILToTensor(),                           # Converts Image to Tensor
        transforms.Resize(IMG_SIZE, antialias=True),        # Resize Images
        transforms.ToDtype(torch.float32, scale=True),      # Converts Data Type & Normalizes
    ])

    samples["img"] = [transform_img(img) for img in samples["img"]]
    samples["class"] = [torch.tensor(c) for c in samples["class"]]
    return samples

def choose_resizing_dimensions():
    total_width = 0
    total_height = 0
    count = 0

    for split in ["train", "valid"]:
        for sample in ds[split]:
            img = sample["img"]
            width, height = img.size
            total_width += width
            total_height += height
            count += 1

    avg_width = total_width / count
    avg_height = total_height / count

    return avg_width, avg_height


# Load dataset
ds=load_dataset('cvdl/oxford-pets')
ds = ds.select_columns(["img", "class"])

width_img, height_img = choose_resizing_dimensions()
IMG_SIZE = (int(width_img), int(height_img))

# Apply transformation to the dataset
ds = ds.with_transform(transform)

# Create data loaders
data_loader_train = DataLoader(ds["train"], batch_size=32)
data_loader_valid = DataLoader(ds["valid"], batch_size=1)




# import matplotlib.pyplot as plt

# for i in range(5):
#     sample = ds["train"][i]          # pick first 5 samples
#     img = sample["img"].permute(1, 2, 0)   # C×H×W → H×W×C
#     plt.figure()
#     plt.imshow(img)
#     plt.title(f"Class: {sample['class'].item()}")
#     plt.axis("off")
#     plt.show()
