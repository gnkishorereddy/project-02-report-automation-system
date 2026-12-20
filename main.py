"""Start the local FastAPI research workbench."""

import uvicorn


def main():
    """Run the API and React frontend on the local development address."""
    uvicorn.run("research_and_analyst.api.main:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
