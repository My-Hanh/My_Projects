# 04 Vision Transformers Lab

## Introduction
In this lab, you will explore Vision Transformers (ViTs), a class of models that apply transformer architectures—originally developed for natural language processing—to computer vision tasks. You will implement your own ViT model, train it from scratch, fine-tune a pretrained ViT, and compare its performance with hierarchical transformer models and convolutional neural networks (CNNs).


## Task I: Understand the Vision Transformer Architecture (1P)
Your first task is to study the concept and architecture of Vision Transformers by reviewing the [original ViT paper](https://arxiv.org/abs/2010.11929) and the foundational [Transformer paper](https://arxiv.org/abs/1706.03762). Focus on the following aspects:

1. **Key Differences**
   - Summarize how Vision Transformers differ from traditional CNNs in the way they process images.

2. **Self-Attention Mechanisms**
   - Explain the role of self-attention in capturing global dependencies within an image.


## Task II: Implement a Vision Transformer (1P)
In this task, you will complete the partial implementation of a ViT model provided in `model.py`.

1. **Patch Embedding**
   - Complete the `PatchEmbed` module by resolving the `TODO` sections.
   - **Hint:** You may use `Conv2D` or `torch.unfold` to divide images into patches.

2. **MLP Module**
   - Complete the `MLP` module by resolving the `TODO` sections.
   - **Hint:** Refer to the activation function used in the original ViT paper.

3. **Attention Mechanism**
   - Complete the `Attention` module by resolving the `TODO` sections.
   - **Hint:** Use integer division (`//`) where appropriate.


## Task III: Train a Vision Transformer from Scratch (2P)
Once your model implementation is complete, train it from scratch using the provided `train.py` script.

1. **Training Setup**
   - Configure the training parameters at the beginning of `train.py`.
   - Ensure that the image dimensions are compatible with the chosen patch size.

2. **Hyperparameter Experiments**
   - Experiment with different hyperparameter configurations (e.g., learning rate, batch size) and document your results.
   - **Hint:** Do not expect strong performance when training from scratch. Explain why the results may be suboptimal.

3. **Model Checkpointing**
   - Save your trained model for later comparison.


## Task IV: Fine-Tune a Pretrained Vision Transformer (2P)
In this task, you will fine-tune a pretrained ViT model using `finetune.py`. The pretrained model was trained on ImageNet-21K.

1. **Adapt the Output Layer**
   - Modify the classification head so that it matches the number of classes in your dataset.

2. **Fine-Tuning Strategies**
   - Fine-tune the entire pretrained model and record its performance.
   - Fine-tune only the final classification layer while freezing all other weights. Record the results of this approach as well.

3. **Performance Comparison**
   - Compare the performance of:
     - The model trained from scratch (Task III)
     - The fully fine-tuned pretrained model
     - The pretrained model with only the final layer fine-tuned


## Task V: Compare with Hierarchical Vision Transformers (2P)
Explore hierarchical transformer architectures such as Swin Transformers by reviewing their model card in [torch-image-models](https://huggingface.co/timm/swinv2_base_window12to16_192to256.ms_in22k_ft_in1k) and their [original publication](https://arxiv.org/abs/2103.14030).

1. **Key Differences**
   - Explain how hierarchical transformers differ from standard ViTs in terms of architecture and functionality.

2. **Fine-Tuning a Swin Transformer**
   - Fine-tune a Swin Transformer on the Oxford Pets dataset and document its performance.

3. **Result Comparison**
   - Compare these results with those obtained in Task IV.


## Task VI: Advanced Exploration (2P)
To deepen your understanding, choose one of the following exploratory tasks:

1. **CNN Comparison**
   - Implement a CNN with approximately the same number of parameters as your ViT and compare their performance on the dataset.

2. **Explore Additional Architectures**
   - Experiment with other architectures available in [pytorch-image-models](https://huggingface.co/timm).

3. **Model Sharing**
   - Publish your trained model on Hugging Face to share it with classmates and enable versioning for future use.

---

### Notes
- **Evaluation Criteria:** Each task is assigned points (P) based on its complexity. Provide clear explanations to obtain full credit.
- **Deliverables:** Present your scripts, explanations, and any visualizations during the lab hand-in session.
- **Hints:** Read all hints carefully — they are designed to help you tackle the more challenging parts of the lab.