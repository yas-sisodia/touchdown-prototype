import os

os.environ.pop("DEEPSEEK_API_KEY", None)        # tests never call the real AI
