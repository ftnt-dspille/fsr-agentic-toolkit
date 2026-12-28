# Platform services and how to inject them

`config` is in the core group (KB 5.3): a view controller may inject it to read the saved settings, the same way
the scaffold's view controller does. Every name below is injected into a controller by its registered name. Add it to `$inject` in parameter
order (rule `inject-array`, `inject-param-mismatch`).

## Contents

- Injection groups
- Adding a service without breaking tests
- Probing for a service you are unsure of
- Queries: Query, PagedCollection, Entity, Modules
- Current record (View Panel)
- Websocket subscriptions
- Events
- Playbooks and connectors

## Injection groups

| Group | Typical for | Names |
|---|---|---|
| Core | every widget | `$scope`, `config`, `$timeout`, `$rootScope` |
| Edit modal | `edit.controller.js` | `$uibModalInstance`, `appModulesService`, `Entity`. In the modal, `config` and `$uibModalInstance` are `$uibModal` locals |
| Querying | list and chart widgets | `PagedCollection`, `Query`, `API`, `$http`, `$resource`, `_` (underscore) |
| View Panel | record widgets | `$state`, `Modules`, `FormEntityService`, `websocketService` |
| Playbooks | button and CTA widgets | `playbookService`, `widgetService` |
| Connectors | enrichment widgets | `connectorService`, `modelMetadatasService` |
| UX | notifications | `toaster`, `ModalService`, `$uibModal` |

## Adding a service without breaking tests

Do not widen a controller's signature to add one. Some suites instantiate controllers with a positional
locals array, and every later argument shifts by one, which fails far from the change. Resolve the new
service lazily instead:

```js
function myWidget100DevCtrl($scope, $timeout, $window, $injector) {
  var $interval = $injector.get('$interval'); // no arity change
```

## Probing for a service you are unsure of

In the browser console on a box, check the injector before you write code against a name:

```js
angular.element(document.body).injector().has('playbookService')   // true or false
```

This works with no devkit. The devkit's full services catalogue (`docs/kb/services-catalog.md`) is the
long form; this file has what widgets use most.

## Queries: Query, PagedCollection, Entity, Modules

A pure logic file cannot use the `Query` service. Build the plain object by hand, with the same shape
`Query.getQuery(true)` returns:

```js
{ logic: 'AND',
  filters: [{ field: 'status.itemValue', operator: 'nin', value: ['Closed'], type: 'string' }],
  aggregates: [{ operator: 'countdistinct', field: '*', alias: 'total' }] }
```

Verified read-only on a FortiSOAR test box: `status.itemValue` with `operator: nin` and `type: "string"`
excluded the given value (2 of 8 incidents were In Progress; `nin` returned 6, and the status groups summed to the
total). The count is read as `hydra:member[0].total`, also verified there. Still unproven: how `nin` treats records
with an empty status. That box had none, so check it on a box that has empty-status records before you rely on it.

```js
const q = new Query({
  logic: 'AND',
  filters: [
    { field: 'severity', operator: 'eq', value: '/api/3/picklists/<uuid>',
      _value: { display: 'Critical', itemValue: 'Critical', '@id': '/api/3/picklists/<uuid>' }, type: 'object' }
  ],
  aggregates: [
    { operator: 'countdistinct', field: '*', alias: 'total' },
    { operator: 'groupby', field: 'status.itemValue', alias: 'status' }
  ],
  __selectFields: ['severity', 'status']
});
q.getQuery(true);   // plain object for $http.post or PagedCollection
q.getFlatQuery();   // flat form for a URL
```

- A count is an aggregate: `countdistinct` on `*`, read `hydra:member[0].total`. Never read rows to count them.
- A group-by needs a scalar: `<picklist>.itemValue`, or a field of the linked record for a lookup. Add
  `$limit` on the request, or the platform stops at 30 groups.
- `Entity` gives fields, relationships and helpers: `new Entity(module).get(id, {$relationships: true})`.
- `Modules` is the leanest REST resource: `Modules.get({module, id, __selectFields: [...]}).$promise`.
- Filter groups nest: an entry of `filters` can be `{logic, filters}`.

## Current record (View Panel)

```js
$state.params.module   // 'alerts' etc.
$state.params.id       // a UUID, not an IRI
```

Build an IRI for a `$http` call as `/api/3/<module>/<id>`. Read the record with `Entity` or `Modules`
and `__selectFields`. On an edit form, `FormEntityService` gives the record the user is editing.
Do not parse the page address for the record (rule `record-from-url`).

## Websocket subscriptions

`websocketService.subscribe` attaches a handler to a record or relationship channel. Always remove it on
`$destroy` (rule `websocket-no-destroy-cleanup`). On a reconnect event (`websocket:reconnect`),
subscribe again inside the handler.

## Events

`$scope.$emit` goes up the scope tree, `$scope.$broadcast` goes down, and `$rootScope.$broadcast` is
app-wide. Platform events you will see: `fieldChange` (a `cs-field` changed),
`updateConfigurationFields`, `csFields:viewValueChange`, `conditional:fieldListChanged` (the filter
builder's field list; broadcast it after your async load), and `$destroy`.

## Playbooks and connectors

- Trigger a playbook by its route, not its uuid (rule `trigger-endpoint-misuse`). The trigger type decides
  the endpoint.
- `executeConnectorAction` takes a real `configId`; a null one picks an arbitrary configuration (rule
  `connector-null-configid`). Resolve the configuration first.
- The connector knows its caller from the `X-User` header. Never send an actor in the body.
