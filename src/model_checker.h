#ifndef MODEL_CHECKER_H
#define MODEL_CHECKER_H

#include "aiger_parser.h"
#include <vector>

class ModelChecker {
public:
    ModelChecker(const AIG& aig);
    
    // Returns true if SAFE, false if FAIL
    bool check(int maxBound, int skip = 0);
    
private:
    // Plain BMC from gaveUpAt+1 to maxBound, used after interpolation gives up
    bool bmcOnly(int gaveUpAt, int maxBound, int skip);
    const AIG& aig;
};

#endif