"""Emit one candidate image reference from validated Actions metadata."""
import os
import re


def checked_env(key, pattern):
    value = os.environ.get(key, '')
    if not re.fullmatch(pattern, value, flags=re.ASCII):
        raise SystemExit(f'Invalid {key}')
    return value


def main():
    component = r'(?:0|[1-9][0-9]{0,3})'
    base = checked_env('BASE_TAG', rf'v{component}\.{component}\.{component}')
    sha = checked_env('GITHUB_SHA', r'[0-9a-f]{40}')
    run = checked_env('GITHUB_RUN_ID', r'[1-9][0-9]{0,19}')
    attempt = checked_env('GITHUB_RUN_ATTEMPT', r'[1-9][0-9]{0,19}')
    slug = r'[a-zA-Z0-9]+(?:[._-][a-zA-Z0-9]+)*'
    repo = checked_env('GITHUB_REPOSITORY', rf'{slug}/{slug}').lower()
    image = f'ghcr.io/{repo}-candidate:candidate-{base}-{sha}-{run}-{attempt}'
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
        output.write(f'base_tag={base}\nimage={image}\n')


if __name__ == '__main__':
    main()
