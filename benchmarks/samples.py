"""Synthetic screenshots with known text, rendered with Windows fonts.

All content is invented for testing. The same input always renders the same image.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = Path("C:/Windows/Fonts")
SIZE = (1280, 800)


@dataclass(frozen=True)
class Sample:
    name: str
    app: str
    title: str
    kind: str  # "code", "terminal" or "article"
    dark: bool
    lines: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@lru_cache(maxsize=16)
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / name), size)


THEMES = {
    True: {"bg": (30, 30, 30), "bar": (45, 45, 48), "fg": (212, 212, 212), "accent": (86, 156, 214)},
    False: {"bg": (255, 255, 255), "bar": (232, 234, 237), "fg": (32, 33, 36), "accent": (26, 90, 180)},
}


def render(
    sample: Sample,
    size: tuple[int, int] = SIZE,
    font_size: int = 16,
    lines: tuple[str, ...] | None = None,
    scroll: int = 0,
    caret: tuple[int, int] | None = None,
) -> Image.Image:
    """Draw a window. ``caret`` is (line, column) of a 2px text cursor."""
    theme = THEMES[sample.dark]
    image = Image.new("RGB", size, theme["bg"])
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size[0], 38), fill=theme["bar"])
    draw.text((16, 10), f"{sample.title} - {sample.app}", font=font("segoeui.ttf", 14), fill=theme["fg"])
    body = font("segoeui.ttf" if sample.kind == "article" else "consola.ttf", font_size)
    step = int(font_size * 1.65)
    visible = (lines if lines is not None else sample.lines)[scroll:]
    y = 64
    for index, line in enumerate(visible):
        if y + step > size[1]:
            break
        if sample.kind == "article" and index == 0 and scroll == 0:
            draw.text((60, y), line, font=font("segoeuib.ttf", font_size + 10), fill=theme["fg"])
            y += step + 16
            continue
        x = 60 if sample.kind == "article" else 56
        if sample.kind == "code":
            draw.text((14, y), f"{index + scroll + 1:>3}", font=body, fill=(128, 128, 128))
        colour = theme["accent"] if line.lstrip().startswith(("def ", "class ", "import ", "from ", "SELECT", "$ ", "PS ")) else theme["fg"]
        draw.text((x, y), line, font=body, fill=colour)
        if caret and caret[0] == index:
            cx = x + draw.textlength(line[: caret[1]], font=body)
            draw.rectangle((cx, y + 1, cx + 1, y + font_size + 2), fill=theme["fg"])
        y += step
    return image


def _s(name: str, app: str, title: str, kind: str, dark: bool, text: str) -> Sample:
    return Sample(name, app, title, kind, dark, tuple(text.strip("\n").split("\n")))


CODE, WEB = "Visual Studio Code", "Google Chrome"

SAMPLES: tuple[Sample, ...] = (
    _s("random_forest", CODE, "model.py - churn-project", "code", True, """
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split

df = pd.read_csv("customers.csv")
X = df.drop(columns=["churned"])
y = df["churned"]
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42
)
forest = RandomForestClassifier(n_estimators=300, max_depth=12)
forest.fit(X_train, y_train)
print("accuracy:", forest.score(X_test, y_test))
"""),
    _s("linear_regression", CODE, "regression.py - housing", "code", False, """
import numpy as np
from sklearn.linear_model import LinearRegression

prices = np.load("house_prices.npy")
area = np.load("floor_area.npy").reshape(-1, 1)

model = LinearRegression()
model.fit(area, prices)
slope = model.coef_[0]
print(f"price per square metre: {slope:.2f}")
"""),
    _s("fastapi", CODE, "api.py - inventory-service", "code", True, """
from fastapi import FastAPI, HTTPException

app = FastAPI(title="Inventory")
stock: dict[int, int] = {}

@app.get("/items/{item_id}")
def read_item(item_id: int):
    if item_id not in stock:
        raise HTTPException(status_code=404, detail="unknown item")
    return {"item_id": item_id, "quantity": stock[item_id]}
"""),
    _s("binary_search", CODE, "search_utils.py - algorithms", "code", True, """
def binary_search(values: list[int], target: int) -> int:
    low, high = 0, len(values) - 1
    while low <= high:
        middle = (low + high) // 2
        if values[middle] == target:
            return middle
        if values[middle] < target:
            low = middle + 1
        else:
            high = middle - 1
    return -1
"""),
    _s("react", CODE, "TodoList.tsx - web-app", "code", False, """
import { useState, useEffect } from "react";

export function TodoList() {
  const [todos, setTodos] = useState<Todo[]>([]);
  useEffect(() => {
    fetch("/api/todos").then(r => r.json()).then(setTodos);
  }, []);
  return (
    <ul>
      {todos.map(todo => <li key={todo.id}>{todo.label}</li>)}
    </ul>
  );
}
"""),
    _s("dockerfile", CODE, "Dockerfile - deploy", "code", True, """
FROM python:3.12-slim
WORKDIR /srv/app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8080
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "wsgi:application"]
"""),
    _s("sql_revenue", CODE, "monthly_report.sql - analytics", "code", True, """
SELECT c.region,
       DATE_TRUNC('month', o.created_at) AS month,
       SUM(o.total_amount) AS revenue,
       COUNT(DISTINCT o.customer_id) AS buyers
FROM orders AS o
INNER JOIN customers AS c ON c.id = o.customer_id
WHERE o.status = 'paid'
GROUP BY c.region, month
ORDER BY month, revenue DESC;
"""),
    _s("sql_window", CODE, "ranking.sql - analytics", "code", False, """
SELECT employee_name,
       department,
       salary,
       RANK() OVER (PARTITION BY department ORDER BY salary DESC) AS pay_rank
FROM employees
WHERE hired_on >= '2022-01-01';
"""),
    _s("python_keyerror", CODE, "Terminal - churn-project", "terminal", True, """
PS C:\\work\\churn> python train.py
Traceback (most recent call last):
  File "C:\\work\\churn\\train.py", line 27, in <module>
    target = frame["churn_label"]
  File "pandas\\core\\frame.py", line 4102, in __getitem__
    indexer = self.columns.get_loc(key)
KeyError: 'churn_label'
PS C:\\work\\churn>
"""),
    _s("import_error", CODE, "Terminal - vision", "terminal", True, """
$ python detect.py --image street.jpg
Traceback (most recent call last):
  File "detect.py", line 3, in <module>
    import cv2
ModuleNotFoundError: No module named 'cv2'
$ pip install opencv-python
Successfully installed opencv-python
"""),
    _s("pytest_output", CODE, "Terminal - inventory-service", "terminal", True, """
$ pytest -q
..F.....                                                         [100%]
================================ FAILURES =================================
_______________________ test_negative_stock_rejected ______________________
    def test_negative_stock_rejected():
>       assert add_stock(item=7, amount=-3) is False
E       assert True is False
tests/test_stock.py:18: AssertionError
1 failed, 7 passed in 0.42s
"""),
    _s("git_conflict", CODE, "Terminal - web-app", "terminal", False, """
$ git merge feature/login-form
Auto-merging src/App.tsx
CONFLICT (content): Merge conflict in src/App.tsx
Automatic merge failed; fix conflicts and then commit the result.
$ git status
You have unmerged paths.
"""),
    _s("npm_error", CODE, "Terminal - dashboard", "terminal", True, """
$ npm run build
> dashboard@1.4.0 build
> vite build
error during build:
RollupError: Could not resolve "./components/Chart" from "src/main.tsx"
npm ERR! code ELIFECYCLE
"""),
    _s("transformers_article", WEB, "How Transformers Work: Attention Explained", "article", False, """
How Transformers Work
A transformer is a neural network architecture built around attention.
Instead of reading a sentence one word at a time, self-attention lets
every token look at every other token and decide which ones matter.
Each token is projected into a query, a key and a value vector.
Stacking several attention heads captures different relationships,
while positional encodings preserve the order of the words.
This design underlies modern large language models.
"""),
    _s("cloud_article", WEB, "What is Cloud Computing? A Beginner's Guide", "article", False, """
What is Cloud Computing?
Cloud computing means renting servers, storage and databases over
the internet instead of buying your own hardware.
Providers offer infrastructure, platforms and software as services.
Elastic scaling lets an application add capacity when traffic grows
and release it afterwards, so you pay only for what you use.
Common concerns include vendor lock-in, latency and data residency.
"""),
    _s("kubernetes_docs", WEB, "Deployments | Kubernetes Documentation", "article", True, """
Deployments
A Deployment manages a set of Pods that run an application workload.
You describe a desired state, and the controller changes the actual
state at a controlled rate.
Use kubectl rollout status to watch an update progress.
If a new release misbehaves, kubectl rollout undo restores the
previous ReplicaSet.
"""),
    _s("python_asyncio", WEB, "asyncio - Asynchronous I/O documentation", "article", True, """
asyncio - Asynchronous I/O
asyncio is a library to write concurrent code using async and await.
Coroutines run on an event loop and yield control while waiting for
network responses or timers.
Use asyncio.gather to run several awaitables concurrently and collect
their results.
Blocking calls should be moved to a thread with asyncio.to_thread.
"""),
    _s("sleep_article", WEB, "Why Sleep Improves Memory - Science Weekly", "article", False, """
Why Sleep Improves Memory
During deep sleep the brain replays the day's experiences.
Researchers believe this replay moves information from short-term
storage in the hippocampus into long-term networks.
Students who sleep after studying tend to recall more the next day.
Consistent bedtimes and less evening screen light both help.
"""),
    _s("recipe", WEB, "Easy Tomato Basil Pasta Recipe", "article", False, """
Easy Tomato Basil Pasta
Boil the spaghetti in salted water until just tender.
Meanwhile, soften sliced garlic in olive oil over a gentle heat.
Add ripe cherry tomatoes and cook until they burst.
Toss the drained pasta through the sauce with torn basil leaves
and a handful of grated parmesan before serving.
"""),
    _s("gradient_descent", WEB, "Gradient Descent - Machine Learning Notes", "article", True, """
Gradient Descent
Gradient descent minimises a loss function by repeatedly stepping in
the direction opposite to the gradient.
The learning rate controls the step size: too large and training
diverges, too small and it crawls.
Stochastic variants estimate the gradient from small mini-batches,
and optimisers such as Adam adapt the step for every parameter.
"""),
)

SAMPLES_BY_NAME = {sample.name: sample for sample in SAMPLES}
