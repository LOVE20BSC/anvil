// SPDX-License-Identifier: MIT
pragma solidity =0.8.37;

import {Script} from "@forge-std/Script.sol";
import {console2} from "@forge-std/console2.sol";

// vm.getCode resolves the linked libraries in this script’s import graph.
import {GroupJoin} from "action/src/GroupJoin.sol";
import {GroupActionExecutor} from "action/src/GroupActionExecutor.sol";
import {GroupServiceExecutor} from "action/src/GroupServiceExecutor.sol";

/// @title DeployLibraries
/// @notice Deploys the libraries required by GroupJoin and the executors and records their addresses.
contract DeployLibraries is Script {
    struct LibraryDeployment {
        string name;
        address deployed;
    }

    function runLibraries() external returns (LibraryDeployment[] memory libraries) {
        string[] memory targets = vm.envString("ACTION_LINK_TARGETS", ",");
        libraries = new LibraryDeployment[](targets.length);

        vm.startBroadcast();
        for (uint256 i = 0; i < targets.length; i++) {
            string memory name = vm.split(targets[i], ":")[1];
            bytes memory creationCode = vm.getCode(targets[i]);
            require(creationCode.length != 0, string.concat("missing artifact for ", name));
            address deployed = _create(creationCode);
            require(deployed.code.length != 0, string.concat("library deployment failed: ", name));
            libraries[i] = LibraryDeployment({name: name, deployed: deployed});
            console2.log(name, deployed);
        }
        vm.stopBroadcast();

        _writeLibraries(libraries);
    }

    function _create(bytes memory code) internal returns (address addr) {
        assembly {
            addr := create(0, add(code, 0x20), mload(code))
        }
    }

    /// @dev Flat {name: address} JSON, consumed by script/local.sh (FOUNDRY_LIBRARIES) and merged into
    ///      export/deployments/anvil31337_dev.json by script/export.py.
    function _writeLibraries(LibraryDeployment[] memory libraries) internal {
        string memory out = "libraries";
        for (uint256 i = 0; i < libraries.length; i++) {
            vm.serializeAddress(out, libraries[i].name, libraries[i].deployed);
        }
        string memory json = vm.serializeUint(out, "chainId", block.chainid);
        vm.writeFile(vm.envString("LIBRARIES_JSON_FILE"), json);
    }
}
