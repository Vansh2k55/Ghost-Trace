"""Labelled search queries over the synthetic samples.

``exact`` queries quote identifiers or messages that appear on screen.
``natural`` queries describe a page, mostly in different words.
The labels were written with the samples, before measuring any results.
"""

from __future__ import annotations

# (type, query, names of the relevant samples)
QUERIES: tuple[tuple[str, str, frozenset[str]], ...] = tuple(
    (kind, query, frozenset(relevant.split()))
    for kind, query, relevant in (
        ("exact", "train_test_split", "random_forest"),
        ("exact", "RandomForestClassifier", "random_forest"),
        ("exact", "LinearRegression", "linear_regression"),
        ("exact", "HTTPException", "fastapi"),
        ("exact", "binary_search", "binary_search"),
        ("exact", "useEffect", "react"),
        ("exact", "gunicorn", "dockerfile"),
        ("exact", "DATE_TRUNC", "sql_revenue"),
        ("exact", "PARTITION BY department", "sql_window"),
        ("exact", "KeyError: 'churn_label'", "python_keyerror"),
        ("exact", "ModuleNotFoundError cv2", "import_error"),
        ("exact", "AssertionError", "pytest_output"),
        ("exact", "RollupError", "npm_error"),
        ("exact", "kubectl rollout undo", "kubernetes_docs"),
        ("exact", "asyncio.to_thread", "python_asyncio"),
        ("natural", "Show me the Python error I encountered", "python_keyerror import_error pytest_output"),
        ("natural", "Find the SQL query I was writing", "sql_revenue sql_window"),
        ("natural", "Show me the article I read about transformers", "transformers_article"),
        ("natural", "Find my random forest implementation", "random_forest"),
        ("natural", "What was I reading about cloud computing", "cloud_article"),
        ("natural", "code where I split data into training and testing sets", "random_forest"),
        ("natural", "predicting house prices from floor area", "linear_regression"),
        ("natural", "web endpoint that returns stock quantity", "fastapi"),
        ("natural", "searching a sorted list efficiently", "binary_search"),
        ("natural", "container image build instructions", "dockerfile"),
        ("natural", "total sales per region each month", "sql_revenue"),
        ("natural", "ordering staff by pay within their team", "sql_window"),
        ("natural", "a missing library could not be imported", "import_error"),
        ("natural", "unit test that failed", "pytest_output"),
        ("natural", "two branches changed the same file", "git_conflict"),
        ("natural", "frontend build failed", "npm_error"),
        ("natural", "how attention works in neural networks", "transformers_article"),
        ("natural", "renting servers instead of buying hardware", "cloud_article"),
        ("natural", "reverting a bad release in a cluster", "kubernetes_docs"),
        ("natural", "running many tasks concurrently in python", "python_asyncio"),
        ("natural", "does rest help students remember", "sleep_article"),
        ("natural", "how to cook dinner with spaghetti", "recipe"),
        ("natural", "optimising a model by following the slope of the loss", "gradient_descent"),
        ("natural", "machine learning code that fits a model", "random_forest linear_regression"),
        ("natural", "to-do list user interface component", "react"),
    )
)
