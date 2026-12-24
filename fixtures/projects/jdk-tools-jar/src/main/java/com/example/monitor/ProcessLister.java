package com.example.monitor;

import com.sun.tools.attach.VirtualMachine;
import com.sun.tools.attach.VirtualMachineDescriptor;

import java.util.ArrayList;
import java.util.List;

/** Lists the Java processes of this machine through the JDK's attach API (tools.jar up to JDK 8). */
public class ProcessLister {

    public List<String> names() {
        List<String> out = new ArrayList<String>();
        for (VirtualMachineDescriptor d : VirtualMachine.list()) {
            out.add(NameFormatter.format(d.id(), d.displayName()));
        }
        return out;
    }
}
