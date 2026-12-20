public class Points
{
    public int Total { get; private set; }

    public void ApplyReward(bool success, int amount)
    {
        if (success)
            Total += amount;
    }
}
