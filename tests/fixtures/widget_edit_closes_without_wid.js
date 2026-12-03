/* Copyright start
   MIT License
   Copyright (c) 2026 Your Team
   Copyright end */
"use strict";
// EDIT controller (thin): the config editor, opened by the SOAR shell as a
// $uibModal. `config` and `$uibModalInstance` are modal LOCALS, so they are in
// $inject (never $injector.get). Rules and shaping live in
// widgetAssets/js/multiModuleCount.js.
(function () {
  angular
    .module("cybersponse")
    .controller("editMultiModuleCount100DevCtrl", editMultiModuleCount100DevCtrl);

  editMultiModuleCount100DevCtrl.$inject = ["$scope", "$uibModalInstance", "$http", "$window", "API", "appModulesService", "config"];

  function editMultiModuleCount100DevCtrl($scope, $uibModalInstance, $http, $window, API, appModulesService, config) {
    var logic = $window.MultiModuleCountLogic;
    var norm = logic.normalizeConfig(config);

    $scope.config = { title: norm.title, modules: norm.modules };
    $scope.moduleOptions = [];
    $scope.modulesLoading = true;
    $scope.modulesError = "";
    $scope.problems = [];
    $scope.info = {}; // module -> { loading, error, fields: [{name,title,query}], values: [] }

    $scope.addModule = function () {
      $scope.config.modules.push({ module: null, label: "", statusField: logic.DEFAULT_STATUS_FIELD, excluded: logic.DEFAULT_EXCLUDED.slice() });
    };
    $scope.removeModule = function (index) { $scope.config.modules.splice(index, 1); };
    $scope.onModuleChange = function (entry) {
      var opt = $scope.moduleOptions.filter(function (o) { return o.module === entry.module; })[0];
      entry.label = opt ? opt.label : logic.titleCase(entry.module);
      entry.statusField = logic.DEFAULT_STATUS_FIELD;
      entry.excluded = logic.DEFAULT_EXCLUDED.slice();
      loadFieldInfo(entry);
    };
    $scope.onStatusFieldChange = function (entry) {
      entry.excluded = [];
      loadValues(entry);
    };
    $scope.isExcluded = function (entry, value) { return entry.excluded.indexOf(value) !== -1; };
    $scope.toggle = function (entry, value) {
      entry.excluded = logic.toggleExcluded(entry.excluded, value, !$scope.isExcluded(entry, value));
    };
    $scope.moduleTaken = function (option, entry) {
      return $scope.config.modules.some(function (e) { return e !== entry && e.module === option.module; });
    };

    function infoFor(entry) { return ($scope.info[entry.module] = $scope.info[entry.module] || { loading: false, error: "", fields: [], values: [] }); }

    function loadFieldInfo(entry) {
      if (!entry.module) return;
      var info = infoFor(entry);
      info.loading = true;
      info.error = "";
      $http.get(API.BASE + "model_metadatas?type=" + encodeURIComponent(entry.module) + "&$relationships=true").then(
        function (resp) {
          info.fields = logic.picklistFields(resp.data);
          if (!info.fields.some(function (f) { return f.name === entry.statusField; }) && info.fields.length) {
            entry.statusField = info.fields[0].name;
          }
          loadValues(entry);
        },
        function () { info.loading = false; info.error = "The fields of this module could not be loaded."; }
      );
    }

    function loadValues(entry) {
      var info = infoFor(entry);
      var field = info.fields.filter(function (f) { return f.name === entry.statusField; })[0];
      if (!field) { info.values = []; info.loading = false; return; }
      info.loading = true;
      $http.post(API.QUERY + "picklists", field.query).then(
        function (resp) { info.values = logic.picklistValues(resp); info.loading = false; },
        function () { info.values = []; info.loading = false; info.error = "The values of this field could not be loaded."; }
      );
    }

    // The harness toolbar honours canSave() before it persists; the platform
    // modal goes through the form submit, which calls save().
    $scope.canSave = function () { return logic.validateConfig($scope.config).length === 0; };
    $scope.save = function () {
      $scope.problems = logic.validateConfig($scope.config);
      if ($scope.problems.length) return;
      $uibModalInstance.close(logic.normalizeConfig($scope.config));
    };
    $scope.cancel = function () { $uibModalInstance.dismiss("cancel"); };

    appModulesService.load(true).then(
      function (mods) {
        $scope.moduleOptions = logic.moduleOptions(mods);
        $scope.modulesLoading = false;
        $scope.config.modules.forEach(loadFieldInfo);
      },
      function () {
        $scope.modulesLoading = false;
        $scope.modulesError = "The list of modules could not be loaded.";
      }
    );
  }
})();
