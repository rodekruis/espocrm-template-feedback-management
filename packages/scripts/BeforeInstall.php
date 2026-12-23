<?php

use Espo\Core\Container;
use Espo\Core\Exceptions\Error;
use Espo\Core\Utils\Metadata;
use Espo\ORM\EntityManager;
use QfaExtension\Retention;

require_once __DIR__ . '/Retention.php';

class BeforeInstall
{
    public function run(Container $container): void
    {
        $package = Retention::package();
        $retained = (new Retention($package))->assertRestorable();
        if ($retained) {
            return;
        }
        $metadata = $container->getByClass(Metadata::class);
        $extension = $container->getByClass(EntityManager::class)
            ->getRDBRepository('Extension')
            ->where(['name' => $package['name']])
            ->findOne();

        foreach ($package['entities'] as $entity) {
            $scope = $metadata->get(['scopes', $entity]);
            $definition = $metadata->get(['entityDefs', $entity]);
            if (
                ($scope !== null && ($scope['module'] ?? null) !== $package['module']) ||
                (($scope !== null || $definition !== null) && !$extension)
            ) {
                $this->refuse($package, $entity);
            }
        }
        foreach ($package['paths'] as $path) {
            if (file_exists($path) && !$extension) {
                $this->refuse($package, $path);
            }
        }
    }

    private function refuse(array $package, string $conflict): never
    {
        throw new Error(
            "{$package['name']} will not overwrite the existing $conflict. " .
            'Use an instance without a conflicting customization.'
        );
    }
}
