# Refolio quick guide

Four steps from a scanned book to a readable PDF.

## 1. Install the extension

Install the [Refolio extension](https://marketplace.visualstudio.com/items?itemName=yoshida-kd.refolio) in VS Code.
As a beta, it is published as a pre-release on the Marketplace. For now it is for Linux (x64).

## 2. Set up

Open **Refolio** in the activity bar and press **Set up**. The extension installs what it needs. Once only; it uses
about 0.4 GB of disk.

## 3. Make a readable PDF

Right-click a scanned PDF in the Explorer and choose **Refolio: Make a clean PDF**. It is in the Command Palette too.

The result is saved beside the scan with `.refolio` added to the name (`book.pdf` → `book.refolio.pdf`). The scan
itself is not changed. A 76-page book scanned at 600 dpi takes about two minutes.

## 4. Check

Press **Open** when it is done to see the result in the viewer. Look through it for a page split in the wrong place
or left tilted, and tell us in the [issues](https://github.com/yoshida-kd/refolio/issues).

## Ask an AI assistant

You can also ask an AI assistant such as Claude Code to “make this PDF readable with Refolio”. Refolio comes with a
[reference](../reference/) written for assistants.

## Read next

- [Scanning tips](../scanning/): small changes to how you scan make a large difference.
- [Guide](../guide/): what Refolio does, the settings, and what the beta cannot do yet.
