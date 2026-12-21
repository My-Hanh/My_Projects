import os
import torch
import torchvision.transforms.v2 as transforms
import optuna
from datasets import load_dataset
from model_cnn import CustomCNN
from model import NeuralNetwork
from torch import nn
from torch.utils.data import DataLoader
from torch.utils.tensorboard.writer import SummaryWriter

# ---------------------------------------------------------------------------------
# hyperparameters (Statische Werte)
# ---------------------------------------------------------------------------------
BATCH_SIZE = 32
IMG_SIZE = (128, 128)
SEED = 42
MAX_EPOCHS_PER_TRIAL = 1000

DEVICE = (
    "cuda"
    if torch.cuda.is_available()
    else "mps"
    if torch.backends.mps.is_available()
    else "cpu"
)


# ---------------------------------------------------------------------------------
# helper classes & functions
# ---------------------------------------------------------------------------------
class EarlyStopper:
    def __init__(self, patience=15, min_delta=0.0):
        self.patience = patience
        self.min_delta = min_delta
        self.counter = 0
        self.max_validation_acc = 0.0

    def early_stop(self, validation_acc):
        if validation_acc > self.max_validation_acc + self.min_delta:
            self.max_validation_acc = validation_acc
            self.counter = 0
        else:
            self.counter += 1
            if self.counter >= self.patience:
                return True
        return False


@torch.inference_mode()
def evaluate(writer, step, dataloader, model, loss_fn):
    num_samples = len(dataloader.dataset)
    num_batches = len(dataloader)
    test_loss, correct = 0, 0
    model.eval()
    for batch in dataloader:
        input, output = batch["img"].to(DEVICE), batch["category"].to(DEVICE)

        pred = model(input)
        test_loss += loss_fn(pred, output).item()
        correct += (pred.argmax(1) == output).type(torch.float).sum().item()

    test_loss /= num_batches
    correct /= num_samples

    # logging
    if writer:
        writer.add_scalar("Loss/Test", test_loss, step)
        writer.add_scalar("Accuracy/Test", correct, step)

    print(f"Test Error: Accuracy: {(100 * correct):>0.1f}%, Avg loss: {test_loss:>8f}")
    return correct  # Wichtig für Optuna!


def train_one_epoch(writer, step, dataloader, model, loss_fn, optimizer):
    num_samples = len(dataloader.dataset)
    num_batches = len(dataloader)
    train_loss, correct = 0, 0
    model.train()
    for idx, batch in enumerate(dataloader):
        input, output = batch["img"].to(DEVICE), batch["category"].to(DEVICE)

        # forward
        pred = model(input)
        loss = loss_fn(pred, output)
        train_loss += loss.item()
        correct += (pred.argmax(1) == output).type(torch.float).sum().item()

        # backward
        loss.backward()
        optimizer.step()
        optimizer.zero_grad()

    # compute metrics
    train_loss /= num_batches
    correct /= num_samples

    # logging
    if writer:
        writer.add_scalar("Loss/Train", train_loss, step)
        writer.add_scalar("Accuracy/Train", correct, step)


# ---------------------------------------------------------------------------------
# Optuna Objective
# ---------------------------------------------------------------------------------
def objective(trial, data_loader_train, data_loader_valid):
    # 1. Hyperparameter-Suchraum
    lr = trial.suggest_float("lr", 1e-5, 1e-2, log=True)
    optimizer_name = trial.suggest_categorical("optimizer", ["SGD"])
    #optimizer_name = trial.suggest_categorical("optimizer", ["Adam", "SGD"])
    weight_decay = trial.suggest_float("weight_decay", 1e-6, 1e-2, log=True)

    # 2. Modell & Setup
    #model = CustomCNN(num_classes=37).to(DEVICE)
    model = NeuralNetwork().to(DEVICE)
    loss_fn = nn.CrossEntropyLoss()

    if optimizer_name == "Adam":
        optimizer = torch.optim.Adam(model.parameters(), lr=lr, weight_decay=weight_decay)
    else:
        optimizer = torch.optim.SGD(model.parameters(), lr=lr, momentum=0.9, weight_decay=weight_decay)

    # Logging, Checkpointing & Early Stopping aufsetzen
    writer = SummaryWriter(log_dir=f"runs/fnn128_hpo_trial_{trial.number}")
    early_stopper = EarlyStopper(patience=15)
    best_acc = 0.0

    # Ordner für Checkpoints anlegen, falls nicht vorhanden
    os.makedirs("checkpoints", exist_ok=True)
    trial_model_path = f"checkpoints/best_model_trial_{trial.number}.pth"

    # 3. Training Loop
    for t in range(MAX_EPOCHS_PER_TRIAL):
        print(f"--- Trial {trial.number} | Epoch {t + 1} ---")
        train_one_epoch(writer, t + 1, data_loader_train, model, loss_fn, optimizer)
        test_acc = evaluate(writer, t + 1, data_loader_valid, model, loss_fn)

        # Checkpoint: Nur speichern, wenn das Modell sich verbessert hat
        if test_acc > best_acc:
            best_acc = test_acc
            torch.save(model.state_dict(), trial_model_path)
            print(f"🌟 Neues bestes Modell für Trial {trial.number} gespeichert! ({best_acc * 100:.2f}%)")

        # Optuna Pruning (bricht ab, wenn der Run hoffnungslos ist)
        trial.report(test_acc, t)
        if trial.should_prune():
            writer.close()
            print("✂️ Trial pruned by Optuna.")
            raise optuna.exceptions.TrialPruned()

        # Early Stopping
        if early_stopper.early_stop(test_acc):
            print(f"🛑 Early stopping in Epoche {t + 1}")
            break

    writer.close()
    return best_acc


# ---------------------------------------------------------------------------------
# Main Funktion
# ---------------------------------------------------------------------------------
def main():
    transform_img = transforms.Compose(
        [
            transforms.PILToTensor(),
            transforms.Resize(IMG_SIZE, antialias=True),
            transforms.ToDtype(torch.float32, scale=True),
        ]
    )

    def transform(samples):
        samples["img"] = [transform_img(img) for img in samples["img"]]
        samples["category"] = [torch.tensor(c) for c in samples["category"]]
        return samples

    print("Lade Datensatz...")
    ds = load_dataset("cvdl/oxford-pets")
    ds = ds.select_columns(["img", "category"])

    # ---------------------------------------------------------
    # NEU: Pre-loading in den RAM ("The Dump")
    # ---------------------------------------------------------
    print("Entpacke und transformiere Bilder in den RAM (das dauert kurz)...")
    train_data = []
    for item in ds["train"]:
        # Transform anwenden
        transformed = transform({"img": [item["img"]], "category": [item["category"]]})
        # Fertigen Tensor abspeichern
        train_data.append({"img": transformed["img"][0], "category": transformed["category"][0]})

    valid_data = []
    for item in ds["valid"]:
        transformed = transform({"img": [item["img"]], "category": [item["category"]]})
        valid_data.append({"img": transformed["img"][0], "category": transformed["category"][0]})

    print(f"Fertig! {len(train_data)} Trainings- und {len(valid_data)} Validierungsbilder im RAM.")

    # DataLoader nutzt nun die vorbereiteten Listen im RAM
    data_loader_train = DataLoader(train_data, batch_size=BATCH_SIZE, shuffle=True)
    data_loader_valid = DataLoader(valid_data, batch_size=1)

    # -----------------------------------------------------------------------------
    # Optuna SQLite Setup für TMUX / Parallele Ausführung
    # -----------------------------------------------------------------------------
    db_url = "sqlite:///hpo_fnn_study_128.db"
    study_name = "fnn_optimization_128"

    # load_if_exists=True erlaubt es 5 Terminals, an derselben Study zu arbeiten
    study = optuna.create_study(
        study_name=study_name,
        storage=db_url,
        load_if_exists=True,
        direction="maximize"
    )

    print(f"🚀 Starte/Resümiere Study '{study_name}' via {db_url}")

    study.optimize(lambda trial: objective(trial, data_loader_train, data_loader_valid), n_trials=8)

    print("\n🏆 BEST TRIAL GESAMT:")
    print(f"  Accuracy: {study.best_trial.value * 100:.2f}%")
    print("  Parameter: ")
    for key, value in study.best_trial.params.items():
        print(f"    {key}: {value}")
    print(f"  Modell-Datei: checkpoints/best_model_trial_{study.best_trial.number}.pth")


if __name__ == "__main__":
    torch.manual_seed(SEED)
    main()