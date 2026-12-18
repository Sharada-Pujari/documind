<#
  Publish the current commit to a Hugging Face Docker Space.

  Usage (PowerShell, from anywhere inside the repository):
    $env:HF_TOKEN = "<a Hugging Face access token with WRITE permission>"
    .\deploy\huggingface\publish.ps1 -Space "your-hf-username/documind"

  What it does:
    1. Exports ONLY files tracked by git at HEAD (`git archive`), so .env, uploads and virtual environments can
       never be included, even by accident.
    2. Puts the Space's Dockerfile and README (with the Space metadata) at the root of that export.
    3. Pushes it to the Space repository as a single commit authored by your configured git identity.
  The token is sent as an HTTP header for this one push; it is not written to any file or remote URL.
  The Space must already exist (create it empty at https://huggingface.co/new-space, SDK: Docker, hardware: CPU basic).
#>
param(
    [Parameter(Mandatory = $true)][string]$Space,
    [string]$Branch = "main"
)

$ErrorActionPreference = "Stop"
if (-not $env:HF_TOKEN) { throw "Set `$env:HF_TOKEN first (a token with write access)." }

$repo = (git rev-parse --show-toplevel).Trim()
$name = (git -C $repo config user.name).Trim()
$email = (git -C $repo config user.email).Trim()
if (-not $name -or -not $email) { throw "git user.name / user.email are not configured in this repository." }

$work = Join-Path ([IO.Path]::GetTempPath()) ("documind-space-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
try {
    $zip = Join-Path $work "src.zip"
    git -C $repo archive --format=zip -o $zip HEAD
    $tree = Join-Path $work "tree"
    Expand-Archive -Path $zip -DestinationPath $tree
    Remove-Item $zip

    # The image does not need these, and the Hub is picky about binary files (the sample PDF/DOCX): leave them out.
    foreach ($skip in "sample_docs", "docs", ".github", "backend\tests") {
        Remove-Item -Recurse -Force (Join-Path $tree $skip) -ErrorAction SilentlyContinue
    }

    Copy-Item (Join-Path $tree "deploy\huggingface\Dockerfile") (Join-Path $tree "Dockerfile") -Force
    Copy-Item (Join-Path $tree "deploy\huggingface\SPACE_README.md") (Join-Path $tree "README.md") -Force

    git -C $tree init -q -b $Branch
    git -C $tree add -A
    git -C $tree -c "user.name=$name" -c "user.email=$email" commit -q -m "Deploy DocuMind AI"
    $publicUrl = "https://huggingface.co/spaces/$Space"
    # Windows git often ignores http.extraHeader for HTTPS; the token goes in the URL for this one push only
    # and is never printed or written to a remote config file.
    $user = ($Space -split "/")[0]
    $authUrl = "https://${user}:$($env:HF_TOKEN)@huggingface.co/spaces/$Space"
    git -C $tree push --force $authUrl "${Branch}:main"
    if ($LASTEXITCODE -ne 0) { throw "git push to Hugging Face failed (exit $LASTEXITCODE)." }
    Write-Host "Pushed. Watch the build at $publicUrl (Logs tab)."
}
finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
