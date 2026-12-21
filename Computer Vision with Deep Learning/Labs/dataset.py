from datasets import load_dataset

ds=load_dataset('cvdl/oxford-pets')
print(ds)
print(ds['train'][0])