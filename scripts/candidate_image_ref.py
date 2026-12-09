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
    checked_env('GITHUB_REPOSITORY', rf'{slug}/{slug}')
    user = checked_env('DOCKERHUB_USERNAME', r'[a-z0-9]+(?:[._-][a-z0-9]+)*')
    # Docker Hub rejects tags over 128 characters: keep the source short and let
    # the run id + attempt carry uniqueness.
    image = f'docker.io/{user}/hermes-agent:candidate-{base}-{sha[:12]}-{run}-{attempt}'
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
        output.write(f'base_tag={base}\nimage={image}\n')


if __name__ == '__main__':
    main()
