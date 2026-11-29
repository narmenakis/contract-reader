# Contract Reader

A local desktop tool for reading contracts in English and Greek. Import a PDF, Word document, or pasted text, then ask about obligations, deadlines, and risks. Open citations beside the answer to inspect the original wording.

> **Developer preview · For informational use only**
>
> Contract Reader helps you get a first impression of a contract and find passages to read more closely. Its output can be incomplete or wrong. It does not provide legal advice and cannot replace a qualified lawyer or legal adviser. Verify the original wording and seek professional advice before acting on a contract or signing it.

## Install and launch

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and open a terminal in this project folder.

```sh
uv run --locked contract-reader
```

The command launches a local browser page. To install a reusable command from this checkout, run `uv tool install .`, then run `contract-reader`. Stop the app with **Ctrl+C** in the terminal that started it. Restart after pulling updates. If you installed the reusable command, run `uv tool install --reinstall .` first.

On macOS, **Download model** downloads, verifies, and installs Ollama when the engine is missing. On Windows or Linux, install [Ollama](https://ollama.com/download) first and make sure the `ollama` command is on your PATH. Then open **Models**, download a model, and select it under **Active model**. Start with `gemma3:4b`. You can also enter an Ollama tag or a compatible public Hugging Face GGUF ID such as `hf.co/owner/repository`. Model downloads need internet access and disk space. Review and chat run on the local engine.

## Read a contract

1. Select **Add contract** and import a PDF, a DOCX file, or pasted text. The [fictional employment agreement](output/pdf/held-out-employment.pdf) is a sample you can try.
2. Choose English or Greek and enter the role you want the answer to address, such as customer or employee.
3. Under **Ask the contract**, choose **First look**, **Main points**, **Potential dangers**, or **Explain a clause**. You can also type your own question. **Full review** runs a longer document-wide review.
4. Click a citation to open its source. In PDF previews, **Previous page** and **Next page** move between pages. Highlighting appears when the original passage can be located reliably. If the model omits citations, the app labels the answer and offers the pages it sent to the model when available.

**Stop response** interrupts generation. **Clear chat** removes the selected contract’s conversation after confirmation. The uploaded contract and its full review remain in the library. To check scanned text, open **Source text** and select **View original page**. Saving a text correction clears that contract’s prior report and chat.

## Scanned PDFs and limits

Scanned pages need Tesseract with the English (`eng`) and modern Greek (`ell`) language data. Check availability under **Models** or run `tesseract --list-langs`. On macOS, install `tesseract` and `tesseract-lang` with Homebrew. On Ubuntu, install `tesseract-ocr`, `tesseract-ocr-eng`, and `tesseract-ocr-ell`. On Windows, install Tesseract with both language packs and put it on PATH.

Uploads are limited to 25 MiB. PDFs may have up to 200 pages. Each rendered page is limited to 12 megapixels. OCR has a per-page timeout of 12 seconds and a document budget of 90 seconds. Check any page marked incomplete, especially where OCR supplies a name, amount, or deadline.

## Local data

The app listens on loopback and starts a separate local Ollama process with cloud features disabled. It stores originals, extracted text, reviews, and chat in an **unencrypted SQLite library** under your operating system’s per-user application data folder. Your operating system’s permissions and disk encryption protect those files. The application does not send contracts to a hosted model.

Model downloads use the shared Ollama model store. Removing a model from Contract Reader removes that tag from the shared store.

## Development

The CI workflow builds and exercises the wheel on macOS, Windows, and Linux using Python 3.11 and 3.12. The browser, OCR, and local model workflows were tested on macOS.

```sh
uv run --locked python -m unittest discover -s tests
```

## License

Contract Reader uses the [PolyForm Noncommercial License 1.0.0](LICENSE). It allows noncommercial use, modification, and sharing under its terms. See the license for its permitted uses and provisions for certain organizations. Commercial use outside those terms requires separate permission from the copyright holder.

Bundled third-party code carries its own terms. See the [markdown-it license](contract_reader/vendor/markdown-it.LICENSE).
