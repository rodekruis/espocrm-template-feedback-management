<?php

use QfaExtension\Retention;

require $argv[1];

function check(bool $condition, string $message): void
{
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

function rejects(callable $action, string $message): void
{
    try {
        $action();
    } catch (RuntimeException | JsonException $error) {
        return;
    }
    throw new RuntimeException($message);
}

$package = Retention::package(dirname($argv[1]));
check($package['entities'] === ['CCodingLevel1', 'CCodingLevel2', 'CCodingLevel3'], 'Built package lists all entities');
$retention = new Retention($package);

$root = sys_get_temp_dir() . '/qfa-retention-' . bin2hex(random_bytes(8));
mkdir($root);
chdir($root);
$scopes = 'custom/Espo/Custom/Resources/metadata/scopes/';
$scope = $scopes . 'CCodingLevel1.json';
$others = [$scopes . 'CCodingLevel2.json', $scopes . 'CCodingLevel3.json'];
$entity = 'custom/Espo/Custom/Resources/metadata/entityDefs/CCodingLevel1.json';
$state = $package['retention'];
mkdir('data');
file_put_contents('data/unrelated.json', '{"keep":true}');

try {
    check(!$retention->assertRestorable(), 'No pending state on a new install');
    $retention->retain();
    foreach ([$scope, ...$others] as $path) {
        check(json_decode(file_get_contents($path))->disabled, "Retained scope is disabled: $path");
    }
    check(!file_exists($entity), 'Entity definitions are not changed');
    check((fileperms($scope) & 0777) === 0644, 'Retained metadata remains readable by the web server');
    check((fileperms($state) & 0777) === 0600, 'Retention backup is private');
    $backup = file_get_contents($state);
    rejects(fn () => $retention->retain(), 'Cannot replace an existing recovery backup');
    check(file_get_contents($state) === $backup, 'Backup survives a duplicate removal attempt');
    rejects(
        fn () => (new Retention(['name' => 'QFA Insight', 'retention' => $state, 'entities' => ['CInsight']]))->restore(),
        'Another package cannot restore this backup'
    );
    $retention->restore();
    foreach ([$scope, ...$others, $entity, $state] as $path) {
        check(!file_exists($path), "Only owned new files are removed: $path");
    }
    check(file_get_contents('data/unrelated.json') === '{"keep":true}', 'Unrelated data is untouched');

    $originalScope = "{\n  \"stars\": true, \"module\": \"QfaCodingFramework\"\n}\n";
    $originalEntity = '{"fields":{"local":{"type":"varchar"}},"links":{"localSources":{"entity":"CLocal"}}}';
    mkdir(dirname($entity), 0777, true);
    file_put_contents($scope, $originalScope);
    chmod($scope, 0640);
    file_put_contents($entity, $originalEntity);
    $retention->retain();
    $retainedScope = file_get_contents($scope);
    check(file_get_contents($entity) === $originalEntity, 'Customer relationships and fields are never changed');
    check((fileperms($scope) & 0777) === 0640, 'Existing access mode is preserved');
    file_put_contents($others[1], '{"administratorChanged":true}');
    $changed = file_get_contents($others[1]);
    rejects(fn () => $retention->restore(), 'Administrator edits to any entity block automatic restoration');
    check(file_get_contents($others[1]) === $changed && file_exists($state), 'Conflicting edits and backup remain intact');
    check(file_get_contents($scope) === $retainedScope, 'A refused restore changes no other entity');
    unlink($others[1]);
    $retention->restore();
    check(file_get_contents($scope) === $originalScope, 'Scope is restored byte-for-byte');
    check(!file_exists($others[0]) && !file_exists($others[1]), 'New stubs are removed');
    check(file_get_contents($entity) === $originalEntity, 'Entity metadata is restored byte-for-byte');
    check((fileperms($scope) & 0777) === 0640, 'Scope access mode is preserved after restore');

    $retention->retain();
    file_put_contents($scope, $originalScope);
    check($retention->assertRestorable(), 'Partially restored state is recoverable');
    $retention->restore();
    check(file_get_contents($entity) === $originalEntity, 'Partial recovery completes without altering original links');

    file_put_contents($state, '{"owner":"Someone else"}');
    rejects(fn () => $retention->restore(), 'Unknown ownership must be refused');
    check(file_get_contents($scope) === $originalScope, 'Invalid ownership does not change metadata');
    unlink($state);
    file_put_contents($others[1], '[');
    rejects(fn () => $retention->retain(), 'Malformed metadata must fail before recovery files are written');
    check(!file_exists($state) && !file_exists($others[0]), 'Invalid inputs leave no success-shaped backup');
    check(file_get_contents($scope) === $originalScope, 'Invalid inputs change no other entity');
    unlink($others[1]);

    $external = $root . '/external.json';
    file_put_contents($external, '{}');
    unlink($scope);
    symlink($external, $scope);
    rejects(fn () => $retention->retain(), 'Symlinks must not redirect lifecycle writes');
    check(file_get_contents($external) === '{}', 'Symlink target is unchanged');
    unlink($scope);
    unlink($external);

    echo "Retention tests passed\n";
} finally {
    foreach ([$scope, ...$others, $entity, $state, 'data/unrelated.json'] as $path) {
        if (is_file($path) || is_link($path)) {
            unlink($path);
        }
    }
    foreach ([
        'custom/Espo/Custom/Resources/metadata/scopes',
        'custom/Espo/Custom/Resources/metadata/entityDefs',
        'custom/Espo/Custom/Resources/metadata',
        'custom/Espo/Custom/Resources',
        'custom/Espo/Custom',
        'custom/Espo',
        'custom',
        'data',
    ] as $directory) {
        if (is_dir($directory)) {
            rmdir($directory);
        }
    }
    chdir(sys_get_temp_dir());
    rmdir($root);
}
