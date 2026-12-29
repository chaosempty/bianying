from PIL import Image
import torch
from torchvision import transforms
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "UniversalFakeDetect"

PREPROCESS = transforms.Compose([
    transforms.CenterCrop(224),
    transforms.ToTensor(),
    transforms.Normalize(
        mean=(0.48145466, 0.4578275, 0.40821073),
        std=(0.26862954, 0.26130258, 0.27577711),
    ),
])

@torch.inference_mode()
def detect_image(image_path: Path) -> float:
    from models.UniversalFakeDetect.models.clip import clip

    encoder, _ = clip.load(str(MODEL_DIR / "ViT-L-14.pt"), device="cpu")
    encoder.eval()

    classifier = torch.nn.Linear(768, 1)
    weights = torch.load(
        MODEL_DIR / "pretrained_weights" / "fc_weights.pth",
        map_location="cpu",
        weights_only=True,
    )
    classifier.load_state_dict(weights)

    with Image.open(image_path) as image:
        image_tensor = PREPROCESS(image).unsqueeze(0)

    features = encoder.encode_image(image_tensor)
    return classifier(features).sigmoid().item()
