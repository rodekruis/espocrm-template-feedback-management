<?php

use Espo\Core\Container;
use Espo\Core\DataManager;
use Espo\Core\Utils\Metadata;
use QfaExtension\Retention;

require_once __DIR__ . '/Retention.php';

class AfterInstall
{
    public function run(Container $container): void
    {
        (new Retention(Retention::package()))->restore();
        $container->getByClass(DataManager::class)->clearCache();
        $container->getByClass(Metadata::class)->init(true);
    }
}
