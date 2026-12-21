import time
import json
import torch
import torchvision.transforms.v2 as transforms
from datasets import load_dataset
from torch import nn
from torch.utils.data import DataLoader

# ---------------------------------------------------------------------------------
# 1. Imports der externen Modelle
# ---------------------------------------------------------------------------------
from model_cnn import CustomCNN
from model import NeuralNetwork
from model_256 import NeuralNetwork_256


# ---------------------------------------------------------------------------------
# 2. Helper Functions
# ---------------------------------------------------------------------------------
def count_parameters(model):
    return sum(p.numel() for p in model.parameters() if p.requires_grad)


@torch.inference_mode()
def evaluate(dataloader, model, loss_fn, device):
    num_samples = len(dataloader.dataset)
    num_batches = len(dataloader)
    test_loss, correct = 0, 0
    model.eval()
    for batch in dataloader:
        input, output = batch["img"].to(device), batch["category"].to(device)
        pred = model(input)
        test_loss += loss_fn(pred, output).item()
        correct += (pred.argmax(1) == output).type(torch.float).sum().item()

    test_loss /= num_batches
    correct /= num_samples
    return test_loss, correct


def train_one_epoch(dataloader, model, loss_fn, optimizer, device):
    model.train()
    for batch in dataloader:
        input, output = batch["img"].to(device), batch["category"].to(device)
        pred = model(input)
        loss = loss_fn(pred, output)

        loss.backward()
        optimizer.step()
        optimizer.zero_grad()


# ---------------------------------------------------------------------------------
# 3. Main Training Loop
# ---------------------------------------------------------------------------------
def main():
    DEVICE = (
        "cuda" if torch.cuda.is_available()
        else "mps" if torch.backends.mps.is_available()
        else "cpu"
    )
    print(f"Using device: {DEVICE}")

    # Optimal configurations from HPO
    configs = [
        {
            "name": "cnn_128", "model_type": "cnn", "img_size": 128,
            "epochs": 40, "batch_size": 32, "lr": 0.001252201376332667,
            "weight_decay": 1.4086596233587567e-06, "opt": "Adam"
        },
        {
            "name": "fnn_128", "model_type": "fnn_128", "img_size": 128,
            "epochs": 65, "batch_size": 32, "lr": 9.587145168815384e-05,
            "weight_decay": 2.2469917218623737e-06, "opt": "Adam"
        },
        {
            "name": "cnn_256", "model_type": "cnn", "img_size": 256,
            "epochs": 105, "batch_size": 32, "lr": 0.0002449919827698743,
            "weight_decay": 7.045657020960484e-05, "opt": "Adam"
        },
        {
            "name": "fnn_256", "model_type": "fnn_256", "img_size": 256,
            "epochs": 54, "batch_size": 32, "lr": 0.001448457426831271,
            "weight_decay": 7.778882535069574e-05, "opt": "SGD", "momentum": 0.9
        }
    ]

    print("Lade Basis-Datensatz...")
    ds_raw = load_dataset("cvdl/oxford-pets")
    ds_raw = ds_raw.select_columns(["img", "category"])

    for config in configs:
        print(
            f"\n{'=' * 50}\nStarting Training for: {config['name']} (Resolution: {config['img_size']}x{config['img_size']})\n{'=' * 50}")
        torch.manual_seed(42)

        # 1. Transform Setup for this specific resolution
        transform_img = transforms.Compose([
            transforms.PILToTensor(),
            transforms.Resize((config["img_size"], config["img_size"]), antialias=True),
            transforms.ToDtype(torch.float32, scale=True),
        ])

        def transform(samples):
            # Hilfsfunktion, um die Tensoren korrekt zu verpacken
            samples["img"] = [transform_img(img) for img in samples["img"]]
            samples["category"] = [torch.tensor(c) for c in samples["category"]]
            return samples

        # ---------------------------------------------------------
        # Pre-loading in den RAM ("The Dump")
        # ---------------------------------------------------------
        print(
            f"Entpacke und transformiere Bilder auf {config['img_size']}x{config['img_size']} in den RAM (das dauert kurz)...")

        train_data = []
        for item in ds_raw["train"]:
            transformed = transform({"img": [item["img"]], "category": [item["category"]]})
            train_data.append({"img": transformed["img"][0], "category": transformed["category"][0]})

        valid_data = []
        for item in ds_raw["valid"]:
            transformed = transform({"img": [item["img"]], "category": [item["category"]]})
            valid_data.append({"img": transformed["img"][0], "category": transformed["category"][0]})

        print(f"Fertig! {len(train_data)} Trainings- und {len(valid_data)} Validierungsbilder im RAM.")

        # PyTorch kann Listen von Dictionaries direkt als Dataset verarbeiten
        data_loader_train = DataLoader(train_data, batch_size=config["batch_size"], shuffle=True)
        data_loader_valid = DataLoader(valid_data, batch_size=config["batch_size"])

        # 2. Initialize Model based on type
        if config["model_type"] == "cnn":
            model = CustomCNN(num_classes=37).to(DEVICE)
        elif config["model_type"] == "fnn_128":
            model = NeuralNetwork().to(DEVICE)
        elif config["model_type"] == "fnn_256":
            model = NeuralNetwork_256().to(DEVICE)

        num_params = count_parameters(model)
        print(f"Total Trainable Parameters: {num_params}")

        # 3. Setup Optimizer & Loss
        loss_fn = nn.CrossEntropyLoss()
        if config["opt"] == "Adam":
            optimizer = torch.optim.Adam(model.parameters(), lr=config["lr"], weight_decay=config["weight_decay"])
        else:
            optimizer = torch.optim.SGD(model.parameters(), lr=config["lr"], weight_decay=config["weight_decay"],
                                        momentum=config.get("momentum", 0.0))

        # 4. Train Model & Measure Time
        start_time = time.time()

        for epoch in range(config["epochs"]):
            train_one_epoch(data_loader_train, model, loss_fn, optimizer, DEVICE)

            # Print Evaluation every 10 epochs or on the last epoch
            if (epoch + 1) % 10 == 0 or epoch == config["epochs"] - 1:
                test_loss, test_acc = evaluate(data_loader_valid, model, loss_fn, DEVICE)
                print(
                    f"Epoch [{epoch + 1}/{config['epochs']}] - Val Loss: {test_loss:.4f}, Val Acc: {test_acc * 100:.2f}%")

        end_time = time.time()

        # Calculate Final Metrics
        total_time = end_time - start_time
        time_per_epoch = total_time / config["epochs"]
        final_test_loss, final_test_acc = evaluate(data_loader_valid, model, loss_fn, DEVICE)

        metrics = {
            "model_name": config["name"],
            "resolution": config["img_size"],
            "epochs_trained": config["epochs"],
            "total_parameters": num_params,
            "total_training_time_seconds": round(total_time, 2),
            "time_per_epoch_seconds": round(time_per_epoch, 4),
            "final_validation_accuracy": round(final_test_acc, 4),
            "final_validation_loss": round(final_test_loss, 4)
        }

        # 5. Save Model and Metrics
        model_path = f"{config['name']}_model.pth"
        json_path = f"{config['name']}_metrics.json"

        torch.save(model.state_dict(), model_path)
        with open(json_path, "w") as f:
            json.dump(metrics, f, indent=4)

        print(f"Saved model weights to {model_path}")
        print(f"Saved metrics to {json_path}")

        # Free up memory before the next run
        del train_data
        del valid_data
        torch.cuda.empty_cache()


if __name__ == "__main__":
    main()