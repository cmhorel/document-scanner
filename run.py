"""Launch the Document Scanner & Approval UI server."""

import uvicorn

if __name__ == "__main__":
    print("Starting Document Scanner & Approval UI at http://localhost:8765")
    uvicorn.run("app.main:app", host="127.0.0.1", port=8765, reload=False)
