<?php

use Espo\Core\Container;
use Espo\Core\DataManager;
use Espo\Core\Utils\Metadata;
use QfaExtension\Retention;

require_once __DIR__ . '/Retention.php';

class AfterUninstall
{
    public function run(Container $container): void
    {
        // EspoCRM 10.0.12 skips this hook during an extension upgrade.
        (new Retention(Retention::package()))->retain();
        $container->getByClass(DataManager::class)->clearCache();
        $container->getByClass(Metadata::class)->init(true);
    }
}
